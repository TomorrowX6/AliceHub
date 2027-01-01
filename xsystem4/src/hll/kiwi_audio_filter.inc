/* Offline sound effect / voice filter DSP for KiwiSoundEngine (AIN v12-v14).
 * Reads presets from the EX tree block (Ｅ＿音声加工 / Ｅ＿サウンド加工 / Ｅ＿声音加工 / Ｅ＿语音加工)
 * and applies the filter chain onto a stereo float PCM buffer with bounded LRU caching.
 */

#ifndef M_PI
#define M_PI 3.14159265358979323846
#endif

#define KIWI_FILTER_MAX_FRAMES (48000u * 60u)
#define KIWI_FILTER_MAX_TAIL_SEC 3.0
#define KIWI_FILTER_MAX_DEPTH 8
#define KIWI_FILTER_CACHE_MAX_ENTRIES 32
#define KIWI_FILTER_CACHE_MAX_BYTES (16u * 1024u * 1024u)

enum kiwi_filter_step_kind {
	KIWI_FILTER_UNKNOWN = 0,
	KIWI_FILTER_SPEED,
	KIWI_FILTER_TIMESTRETCH,
	KIWI_FILTER_LPF,
	KIWI_FILTER_HPF,
	KIWI_FILTER_BPF,
	KIWI_FILTER_EQ,
	KIWI_FILTER_GAIN,
	KIWI_FILTER_CLIP,
	KIWI_FILTER_LIMIT,
	KIWI_FILTER_ALLPASS,
	KIWI_FILTER_COMB,
	KIWI_FILTER_MULTICOMB,
	KIWI_FILTER_MULTITAP,
	KIWI_FILTER_REVERB,
	KIWI_FILTER_REVERB_NOER,
	KIWI_FILTER_PITCHSHIFT,
	KIWI_FILTER_PITCH,
	KIWI_FILTER_PITCHDUAL,
};

struct kiwi_pcm {
	float *samples; /* stereo interleaved: frames * 2 */
	uint_least32_t frames;
	int samplerate;
};

struct kiwi_filter_cache_entry {
	char *key;
	struct audio_pcm_buf *pcm;
	uint_least32_t orig_frames;
	enum asset_type asset_type;
	size_t bytes;
	uint64_t last_use;
};

static struct ex *kiwi_filter_ex = NULL;
static struct ex_tree *kiwi_filter_root = NULL;
static bool kiwi_filter_loaded = false;
static char *kiwi_filter_ex_path = NULL;
static struct kiwi_filter_cache_entry kiwi_filter_cache[KIWI_FILTER_CACHE_MAX_ENTRIES];
static size_t kiwi_filter_cache_bytes = 0;
static uint64_t kiwi_filter_cache_clock = 0;
static struct hash_table *kiwi_filter_warned = NULL;

static bool kiwi_bytes_eq(const char *a, size_t alen, const char *b, size_t blen)
{
	return alen == blen && !memcmp(a, b, alen);
}

static bool is_ex_sound_filter_tree_name(const char *name, size_t len)
{
	static const struct { const char *bytes; size_t len; } names[] = {
		/* Ｅ＿音声加工 (CP932 / GBK / UTF-8) */
		{ "\x82\x64\x81\x51\x89\xb9\x90\xba\x89\xc1\x8d\x48", 12 },
		{ "\xa3\xc5\xa3\xdf\xd2\xf4\xc9\xf9\xbc\xd3\xb9\xa4", 12 },
		{ "\xef\xbc\xa5\xef\xbc\xbf\xe9\x9f\xb3\xe5\xa3\xb0\xe5\x8a\xa0\xe5\xb7\xa5", 18 },
		/* Ｅ＿サウンド加工 (CP932 / GBK / UTF-8) */
		{ "\x82\x64\x81\x51\x83\x54\x83\x45\x83\x93\x83\x68\x89\xc1\x8d\x48", 16 },
		{ "\xa3\xc5\xa3\xdf\xa5\xb5\xa5\xa6\xa5\xf3\xa5\xc9\xbc\xd3\xb9\xa4", 16 },
		{ "\xef\xbc\xa5\xef\xbc\xbf\xe3\x82\xb5\xe3\x82\xa6\xe3\x83\xb3\xe3\x83\x89\xe5\x8a\xa0\xe5\xb7\xa5", 24 },
		/* Ｅ＿声音加工 (CP932 / GBK / UTF-8) */
		{ "\x82\x64\x81\x51\x90\xba\x89\xb9\x89\xc1\x8d\x48", 12 },
		{ "\xa3\xc5\xa3\xdf\xc9\xf9\xd2\xf4\xbc\xd3\xb9\xa4", 12 },
		{ "\xef\xbc\xa5\xef\xbc\xbf\xe5\xa3\xb0\xe9\x9f\xb3\xe5\x8a\xa0\xe5\xb7\xa5", 18 },
		/* Ｅ＿语音加工 (GBK / UTF-8) */
		{ "\xa3\xc5\xa3\xdf\xd3\xef\xd2\xf4\xbc\xd3\xb9\xa4", 12 },
		{ "\xef\xbc\xa5\xef\xbc\xbf\xe8\xaf\xad\xe9\x9f\xb3\xe5\x8a\xa0\xe5\xb7\xa5", 18 },
	};
	for (size_t i = 0; i < sizeof(names) / sizeof(*names); i++) {
		if (kiwi_bytes_eq(name, len, names[i].bytes, names[i].len))
			return true;
	}
	return false;
}

static bool is_filter_type_leaf_name(const char *name, size_t len)
{
	/* 種類 (CP932 / GBK / UTF-8) and 种类 (GBK / UTF-8) and ASCII "type" */
	return kiwi_bytes_eq(name, len, "\x8e\xed\x97\xde", 4)
		|| kiwi_bytes_eq(name, len, "\xb7\x4e\xee\x90", 4)
		|| kiwi_bytes_eq(name, len, "\xe7\xa8\xae\xe9\xa1\x9e", 6)
		|| kiwi_bytes_eq(name, len, "\xd6\xd6\xc0\xe0", 4)
		|| kiwi_bytes_eq(name, len, "\xe7\xa7\x8d\xe7\xb1\xbb", 6)
		|| kiwi_bytes_eq(name, len, "type", 4);
}

static enum kiwi_filter_step_kind classify_filter_step_kind(const char *name, size_t len)
{
	static const struct {
		enum kiwi_filter_step_kind kind;
		const char *bytes;
		size_t len;
	} table[] = {
		/* スピード / 速度 */
		{ KIWI_FILTER_SPEED, "\x83\x58\x83\x73\x81\x5b\x83\x68", 8 },
		{ KIWI_FILTER_SPEED, "\xa5\xb9\xa5\xd4\xa9\x60\xa5\xc9", 8 },
		{ KIWI_FILTER_SPEED, "\xe3\x82\xb9\xe3\x83\x94\xe3\x83\xbc\xe3\x83\x89", 12 },
		{ KIWI_FILTER_SPEED, "\x91\xac\x93\x78", 4 },
		{ KIWI_FILTER_SPEED, "\xcb\xd9\xb6\xc8", 4 },
		{ KIWI_FILTER_SPEED, "\xe9\x80\x9f\xe5\xba\xa6", 6 },
		/* タイムストレッチ / 时间拉伸 */
		{ KIWI_FILTER_TIMESTRETCH, "\x83\x5e\x83\x43\x83\x80\x83\x58\x83\x67\x83\x8c\x83\x62\x83\x60", 16 },
		{ KIWI_FILTER_TIMESTRETCH, "\xa5\xbf\xa5\xa4\xa5\xe0\xa5\xb9\xa5\xc8\xa5\xec\xa5\xc3\xa5\xc1", 16 },
		{ KIWI_FILTER_TIMESTRETCH, "\xe3\x82\xbf\xe3\x82\xa4\xe3\x83\xa0\xe3\x82\xb9\xe3\x83\x88\xe3\x83\xac\xe3\x83\x83\xe3\x83\x81", 24 },
		{ KIWI_FILTER_TIMESTRETCH, "\xca\xb1\xbc\xe4\xc0\xad\xc9\xec", 8 },
		{ KIWI_FILTER_TIMESTRETCH, "\xe6\x97\xb6\xe9\x97\xb4\xe6\x8b\x89\xe4\xbc\xb8", 12 },
		/* ローパスフィルタ / 低通滤波器 */
		{ KIWI_FILTER_LPF, "\x83\x8d\x81\x5b\x83\x70\x83\x58\x83\x74\x83\x42\x83\x8b\x83\x5e", 16 },
		{ KIWI_FILTER_LPF, "\xa5\xed\xa9\x60\xa5\xd1\xa5\xb9\xa5\xd5\xa5\xa3\xa5\xeb\xa5\xbf", 16 },
		{ KIWI_FILTER_LPF, "\xe3\x83\xad\xe3\x83\xbc\xe3\x83\x91\xe3\x82\xb9\xe3\x83\x95\xe3\x82\xa3\xe3\x83\xab\xe3\x82\xbf", 24 },
		{ KIWI_FILTER_LPF, "\xb5\xcd\xcd\xa8\xc2\xcb\xb2\xa8\xc6\xf7", 10 },
		{ KIWI_FILTER_LPF, "\xe4\xbd\x8e\xe9\x80\x9a\xe6\xbb\xa4\xe6\xb3\xa2\xe5\x99\xa8", 15 },
		/* ハイパスフィルタ / 高通滤波器 */
		{ KIWI_FILTER_HPF, "\x83\x6e\x83\x43\x83\x70\x83\x58\x83\x74\x83\x42\x83\x8b\x83\x5e", 16 },
		{ KIWI_FILTER_HPF, "\xa5\xcf\xa5\xa4\xa5\xd1\xa5\xb9\xa5\xd5\xa5\xa3\xa5\xeb\xa5\xbf", 16 },
		{ KIWI_FILTER_HPF, "\xe3\x83\x8f\xe3\x82\xa4\xe3\x83\x91\xe3\x82\xb9\xe3\x83\x95\xe3\x82\xa3\xe3\x83\xab\xe3\x82\xbf", 24 },
		{ KIWI_FILTER_HPF, "\xb8\xdf\xcd\xa8\xc2\xcb\xb2\xa8\xc6\xf7", 10 },
		{ KIWI_FILTER_HPF, "\xe9\xab\x98\xe9\x80\x9a\xe6\xbb\xa4\xe6\xb3\xa2\xe5\x99\xa8", 15 },
		/* バンドパスフィルタ / 带通滤波器 */
		{ KIWI_FILTER_BPF, "\x83\x6f\x83\x93\x83\x68\x83\x70\x83\x58\x83\x74\x83\x42\x83\x8b\x83\x5e", 18 },
		{ KIWI_FILTER_BPF, "\xa5\xd0\xa5\xf3\xa5\xc9\xa5\xd1\xa5\xb9\xa5\xd5\xa5\xa3\xa5\xeb\xa5\xbf", 18 },
		{ KIWI_FILTER_BPF, "\xe3\x83\x90\xe3\x83\xb3\xe3\x83\x89\xe3\x83\x91\xe3\x82\xb9\xe3\x83\x95\xe3\x82\xa3\xe3\x83\xab\xe3\x82\xbf", 27 },
		{ KIWI_FILTER_BPF, "\xb4\xf8\xcd\xa8\xc2\xcb\xb2\xa8\xc6\xf7", 10 },
		{ KIWI_FILTER_BPF, "\xe5\xb8\xa6\xe9\x80\x9a\xe6\xbb\xa4\xe6\xb3\xa2\xe5\x99\xa8", 15 },
		/* イコライザ / 均衡器 */
		{ KIWI_FILTER_EQ, "\x83\x43\x83\x52\x83\x89\x83\x43\x83\x55", 10 },
		{ KIWI_FILTER_EQ, "\xa5\xa4\xa5\xb3\xa5\xe9\xa5\xa4\xa5\xb6", 10 },
		{ KIWI_FILTER_EQ, "\xe3\x82\xa4\xe3\x82\xb3\xe3\x83\xa9\xe3\x82\xa4\xe3\x82\xb6", 15 },
		{ KIWI_FILTER_EQ, "\x8b\xcf\x8d\x74\x8a\xed", 6 },
		{ KIWI_FILTER_EQ, "\xbe\xf9\xba\xe2\xc6\xf7", 6 },
		{ KIWI_FILTER_EQ, "\xe5\x9d\x87\xe8\xa1\xa1\xe5\x99\xa8", 9 },
		/* ゲイン / 增益 */
		{ KIWI_FILTER_GAIN, "\x83\x51\x83\x43\x83\x93", 6 },
		{ KIWI_FILTER_GAIN, "\xa5\xb2\xa5\xa4\xa5\xf3", 6 },
		{ KIWI_FILTER_GAIN, "\xe3\x82\xb2\xe3\x82\xa4\xe3\x83\xb3", 9 },
		{ KIWI_FILTER_GAIN, "\xed\x81\x89\x76", 4 },
		{ KIWI_FILTER_GAIN, "\xd4\xf6\xd2\xe6", 4 },
		{ KIWI_FILTER_GAIN, "\xe5\xa2\x9e\xe7\x9b\x8a", 6 },
		/* クリップ / 剪切 */
		{ KIWI_FILTER_CLIP, "\x83\x4e\x83\x8a\x83\x62\x83\x76", 8 },
		{ KIWI_FILTER_CLIP, "\xa5\xaf\xa5\xea\xa5\xc3\xa5\xd7", 8 },
		{ KIWI_FILTER_CLIP, "\xe3\x82\xaf\xe3\x83\xaa\xe3\x83\x83\xe3\x83\x97", 12 },
		{ KIWI_FILTER_CLIP, "\x99\x92\x90\xd8", 4 },
		{ KIWI_FILTER_CLIP, "\xbc\xf4\xc7\xd0", 4 },
		{ KIWI_FILTER_CLIP, "\xe5\x89\xaa\xe5\x88\x87", 6 },
		/* リミット / 极限 */
		{ KIWI_FILTER_LIMIT, "\x83\x8a\x83\x7e\x83\x62\x83\x67", 8 },
		{ KIWI_FILTER_LIMIT, "\xa5\xea\xa5\xdf\xa5\xc3\xa5\xc8", 8 },
		{ KIWI_FILTER_LIMIT, "\xe3\x83\xaa\xe3\x83\x9f\xe3\x83\x83\xe3\x83\x88", 12 },
		{ KIWI_FILTER_LIMIT, "\xbc\xab\xcf\xde", 4 },
		{ KIWI_FILTER_LIMIT, "\xe6\x9e\x81\xe9\x99\x90", 6 },
		/* オールパスフィルタ / 全通滤波器 */
		{ KIWI_FILTER_ALLPASS, "\x83\x49\x81\x5b\x83\x8b\x83\x70\x83\x58\x83\x74\x83\x42\x83\x8b\x83\x5e", 18 },
		{ KIWI_FILTER_ALLPASS, "\xa5\xaa\xa9\x60\xa5\xeb\xa5\xd1\xa5\xb9\xa5\xd5\xa5\xa3\xa5\xeb\xa5\xbf", 18 },
		{ KIWI_FILTER_ALLPASS, "\xe3\x82\xaa\xe3\x83\xbc\xe3\x83\xab\xe3\x83\x91\xe3\x82\xb9\xe3\x83\x95\xe3\x82\xa3\xe3\x83\xab\xe3\x82\xbf", 27 },
		{ KIWI_FILTER_ALLPASS, "\xc8\xab\xcd\xa8\xc2\xcb\xb2\xa8\xc6\xf7", 10 },
		{ KIWI_FILTER_ALLPASS, "\xe5\x85\xa8\xe9\x80\x9a\xe6\xbb\xa4\xe6\xb3\xa2\xe5\x99\xa8", 15 },
		/* コムフィルタ / 梳状滤波器 */
		{ KIWI_FILTER_COMB, "\x83\x52\x83\x80\x83\x74\x83\x42\x83\x8b\x83\x5e", 12 },
		{ KIWI_FILTER_COMB, "\xa5\xb3\xa5\xe0\xa5\xd5\xa5\xa3\xa5\xeb\xa5\xbf", 12 },
		{ KIWI_FILTER_COMB, "\xe3\x82\xb3\xe3\x83\xa0\xe3\x83\x95\xe3\x82\xa3\xe3\x83\xab\xe3\x82\xbf", 18 },
		{ KIWI_FILTER_COMB, "\xca\xe1\xd7\xb4\xc2\xcb\xb2\xa8\xc6\xf7", 10 },
		{ KIWI_FILTER_COMB, "\xe6\xa2\xb3\xe7\x8a\xb6\xe6\xbb\xa4\xe6\xb3\xa2\xe5\x99\xa8", 15 },
		/* マルチコムフィルタ / 多重梳状滤波器 */
		{ KIWI_FILTER_MULTICOMB, "\x83\x7d\x83\x8b\x83\x60\x83\x52\x83\x80\x83\x74\x83\x42\x83\x8b\x83\x5e", 18 },
		{ KIWI_FILTER_MULTICOMB, "\xa5\xde\xa5\xeb\xa5\xc1\xa5\xb3\xa5\xe0\xa5\xd5\xa5\xa3\xa5\xeb\xa5\xbf", 18 },
		{ KIWI_FILTER_MULTICOMB, "\xe3\x83\x9e\xe3\x83\xab\xe3\x83\x81\xe3\x82\xb3\xe3\x83\xa0\xe3\x83\x95\xe3\x82\xa3\xe3\x83\xab\xe3\x82\xbf", 27 },
		{ KIWI_FILTER_MULTICOMB, "\xb6\xe0\xd6\xd8\xca\xe1\xd7\xb4\xc2\xcb\xb2\xa8\xc6\xf7", 14 },
		{ KIWI_FILTER_MULTICOMB, "\xe5\xa4\x9a\xe9\x87\x8d\xe6\xa2\xb3\xe7\x8a\xb6\xe6\xbb\xa4\xe6\xb3\xa2\xe5\x99\xa8", 21 },
		/* マルチタップディレイ / 多重延迟 */
		{ KIWI_FILTER_MULTITAP, "\x83\x7d\x83\x8b\x83\x60\x83\x5e\x83\x62\x83\x76\x83\x66\x83\x42\x83\x8c\x83\x43", 20 },
		{ KIWI_FILTER_MULTITAP, "\xa5\xde\xa5\xeb\xa5\xc1\xa5\xbf\xa5\xc3\xa5\xd7\xa5\xc7\xa5\xa3\xa5\xec\xa5\xa4", 20 },
		{ KIWI_FILTER_MULTITAP, "\xe3\x83\x9e\xe3\x83\xab\xe3\x83\x81\xe3\x82\xbf\xe3\x83\x83\xe3\x83\x97\xe3\x83\x87\xe3\x82\xa3\xe3\x83\xac\xe3\x82\xa4", 30 },
		{ KIWI_FILTER_MULTITAP, "\xb6\xe0\xd6\xd8\xd1\xd3\xb3\xd9", 8 },
		{ KIWI_FILTER_MULTITAP, "\xe5\xa4\x9a\xe9\x87\x8d\xe5\xbb\xb6\xe8\xbf\x9f", 12 },
		/* リバーブ / 混响 */
		{ KIWI_FILTER_REVERB, "\x83\x8a\x83\x6f\x81\x5b\x83\x75", 8 },
		{ KIWI_FILTER_REVERB, "\xa5\xea\xa5\xd0\xa9\x60\xa5\xd6", 8 },
		{ KIWI_FILTER_REVERB, "\xe3\x83\xaa\xe3\x83\x90\xe3\x83\xbc\xe3\x83\x96", 12 },
		{ KIWI_FILTER_REVERB, "\xbb\xec\xcf\xec", 4 },
		{ KIWI_FILTER_REVERB, "\xe6\xb7\xb7\xe5\x93\x8d", 6 },
		/* リバーブ（軽量） / 混响（轻度/轻量） */
		{ KIWI_FILTER_REVERB_NOER, "\x83\x8a\x83\x6f\x81\x5b\x83\x75\x81\x69\x8c\x79\x97\xca\x81\x6a", 16 },
		{ KIWI_FILTER_REVERB_NOER, "\xa5\xea\xa5\xd0\xa9\x60\xa5\xd6\xa3\xa8\xdd\x58\xc1\xbf\xa3\xa9", 16 },
		{ KIWI_FILTER_REVERB_NOER, "\xe3\x83\xaa\xe3\x83\x90\xe3\x83\xbc\xe3\x83\x96\xef\xbc\x88\xe8\xbb\xbd\xe9\x87\x8f\xef\xbc\x89", 24 },
		{ KIWI_FILTER_REVERB_NOER, "\xa5\xea\xa5\xd0\xa9\x60\xa5\xd6\xa3\xa8\xc7\xe1\xc1\xbf\xa3\xa9", 16 },
		{ KIWI_FILTER_REVERB_NOER, "\xe3\x83\xaa\xe3\x83\x90\xe3\x83\xbc\xe3\x83\x96\xef\xbc\x88\xe8\xbd\xbb\xe9\x87\x8f\xef\xbc\x89", 24 },
		{ KIWI_FILTER_REVERB_NOER, "\xbb\xec\xcf\xec\xa3\xa8\xc7\xe1\xb6\xc8\xa3\xa9", 12 },
		{ KIWI_FILTER_REVERB_NOER, "\xe6\xb7\xb7\xe5\x93\x8d\xef\xbc\x88\xe8\xbd\xbb\xe5\xba\xa6\xef\xbc\x89", 18 },
		{ KIWI_FILTER_REVERB_NOER, "\xbb\xec\xcf\xec\xa3\xa8\xc7\xe1\xc1\xbf\xa3\xa9", 12 },
		{ KIWI_FILTER_REVERB_NOER, "\xe6\xb7\xb7\xe5\x93\x8d\xef\xbc\x88\xe8\xbd\xbb\xe9\x87\x8f\xef\xbc\x89", 18 },
		/* ピッチシフト / 变调 */
		{ KIWI_FILTER_PITCHSHIFT, "\x83\x73\x83\x62\x83\x60\x83\x56\x83\x74\x83\x67", 12 },
		{ KIWI_FILTER_PITCHSHIFT, "\xa5\xd4\xa5\xc3\xa5\xc1\xa5\xb7\xa5\xd5\xa5\xc8", 12 },
		{ KIWI_FILTER_PITCHSHIFT, "\xe3\x83\x94\xe3\x83\x83\xe3\x83\x81\xe3\x82\xb7\xe3\x83\x95\xe3\x83\x88", 18 },
		{ KIWI_FILTER_PITCHSHIFT, "\xb1\xe4\xb5\xf7", 4 },
		{ KIWI_FILTER_PITCHSHIFT, "\xe5\x8f\x98\xe8\xb0\x83", 6 },
		/* ピッチ / 音高 */
		{ KIWI_FILTER_PITCH, "\x83\x73\x83\x62\x83\x60", 6 },
		{ KIWI_FILTER_PITCH, "\xa5\xd4\xa5\xc3\xa5\xc1", 6 },
		{ KIWI_FILTER_PITCH, "\xe3\x83\x94\xe3\x83\x83\xe3\x83\x81", 9 },
		{ KIWI_FILTER_PITCH, "\x89\xb9\x8d\x82", 4 },
		{ KIWI_FILTER_PITCH, "\xd2\xf4\xb8\xdf", 4 },
		{ KIWI_FILTER_PITCH, "\xe9\x9f\xb3\xe9\xab\x98", 6 },
		/* ピッチデュアル / 双音高 */
		{ KIWI_FILTER_PITCHDUAL, "\x83\x73\x83\x62\x83\x60\x83\x66\x83\x85\x83\x41\x83\x8b", 14 },
		{ KIWI_FILTER_PITCHDUAL, "\xa5\xd4\xa5\xc3\xa5\xc1\xa5\xc7\xa5\xe5\xa5\xa2\xa5\xeb", 14 },
		{ KIWI_FILTER_PITCHDUAL, "\xe3\x83\x94\xe3\x83\x83\xe3\x83\x81\xe3\x83\x87\xe3\x83\xa5\xe3\x82\xa2\xe3\x83\xab", 21 },
		{ KIWI_FILTER_PITCHDUAL, "\x91\x6f\x89\xb9\x8d\x82", 6 },
		{ KIWI_FILTER_PITCHDUAL, "\xcb\xab\xd2\xf4\xb8\xdf", 6 },
		{ KIWI_FILTER_PITCHDUAL, "\xe5\x8f\x8c\xe9\x9f\xb3\xe9\xab\x98", 9 },
	};
	for (size_t i = 0; i < sizeof(table) / sizeof(*table); i++) {
		if (kiwi_bytes_eq(name, len, table[i].bytes, table[i].len))
			return table[i].kind;
	}
	return KIWI_FILTER_UNKNOWN;
}

static void kiwi_filter_cache_clear(void)
{
	for (int i = 0; i < KIWI_FILTER_CACHE_MAX_ENTRIES; i++) {
		free(kiwi_filter_cache[i].key);
		audio_pcm_buf_unref(kiwi_filter_cache[i].pcm);
		memset(&kiwi_filter_cache[i], 0, sizeof(kiwi_filter_cache[i]));
	}
	kiwi_filter_cache_bytes = 0;
}

static void kiwi_filter_clear_state(void)
{
	kiwi_filter_cache_clear();
	if (kiwi_filter_ex) {
		ex_free(kiwi_filter_ex);
		kiwi_filter_ex = NULL;
	}
	kiwi_filter_root = NULL;
	kiwi_filter_loaded = false;
	free(kiwi_filter_ex_path);
	kiwi_filter_ex_path = NULL;
	if (kiwi_filter_warned) {
		ht_free(kiwi_filter_warned);
		kiwi_filter_warned = NULL;
	}
}

static bool match_ex_sound_filter_block(const char *name, size_t name_len,
		enum ex_value_type type, void *user)
{
	(void)user;
	return type == EX_TREE && is_ex_sound_filter_tree_name(name, name_len);
}

static void kiwi_filter_ensure_loaded(void)
{
	const char *cur_path = config.ex_path ? config.ex_path : "";
	if (kiwi_filter_loaded) {
		if (kiwi_filter_ex_path && strcmp(kiwi_filter_ex_path, cur_path) == 0)
			return;
		kiwi_filter_clear_state();
	}
	kiwi_filter_loaded = true;
	kiwi_filter_ex_path = xstrdup(cur_path);
	if (!config.ex_path || !config.ex_path[0])
		return;
	kiwi_filter_ex = ex_read_blocks_file(config.ex_path, match_ex_sound_filter_block, NULL);
	if (!kiwi_filter_ex)
		return;
	for (unsigned b = 0; b < kiwi_filter_ex->nr_blocks; b++) {
		struct ex_block *blk = &kiwi_filter_ex->blocks[b];
		if (blk->val.type == EX_TREE && blk->name && blk->name->size > 0
				&& is_ex_sound_filter_tree_name(blk->name->text, (size_t)blk->name->size)) {
			kiwi_filter_root = blk->val.tree;
			break;
		}
	}
}

static struct ex_tree *kiwi_filter_find_child(struct ex_tree *tree, const char *name)
{
	if (!tree || tree->is_leaf || !name)
		return NULL;
	size_t nlen = strlen(name);
	for (unsigned i = 0; i < tree->nr_children; i++) {
		struct ex_tree *c = &tree->children[i];
		struct string *cn = c->is_leaf ? c->leaf.name : c->name;
		if (cn && (size_t)cn->size == nlen && !memcmp(cn->text, name, nlen))
			return c;
	}
	return NULL;
}

static float kiwi_filter_get_float(struct ex_tree *step, const char *key, float fallback)
{
	struct ex_tree *leaf = kiwi_filter_find_child(step, key);
	if (!leaf || !leaf->is_leaf)
		return fallback;
	if (leaf->leaf.value.type == EX_FLOAT && isfinite(leaf->leaf.value.f))
		return leaf->leaf.value.f;
	if (leaf->leaf.value.type == EX_INT)
		return (float)leaf->leaf.value.i;
	return fallback;
}

static int kiwi_filter_get_int(struct ex_tree *step, const char *key, int fallback)
{
	struct ex_tree *leaf = kiwi_filter_find_child(step, key);
	if (!leaf || !leaf->is_leaf)
		return fallback;
	if (leaf->leaf.value.type == EX_INT)
		return leaf->leaf.value.i;
	if (leaf->leaf.value.type == EX_FLOAT && isfinite(leaf->leaf.value.f))
		return (int)lroundf(leaf->leaf.value.f);
	return fallback;
}

static size_t kiwi_filter_get_int_list(struct ex_tree *step, const char *key,
		int *out, size_t max_items)
{
	struct ex_tree *leaf = kiwi_filter_find_child(step, key);
	if (!leaf || !leaf->is_leaf || leaf->leaf.value.type != EX_LIST || !leaf->leaf.value.list)
		return 0;
	struct ex_list *list = leaf->leaf.value.list;
	size_t n = 0;
	for (unsigned i = 0; i < list->nr_items && n < max_items; i++) {
		struct ex_value *v = &list->items[i].value;
		if (v->type == EX_INT)
			out[n++] = v->i;
		else if (v->type == EX_FLOAT && isfinite(v->f))
			out[n++] = (int)lroundf(v->f);
	}
	return n;
}

static enum kiwi_filter_step_kind kiwi_filter_step_type(struct ex_tree *step)
{
	if (!step || step->is_leaf)
		return KIWI_FILTER_UNKNOWN;
	for (unsigned i = 0; i < step->nr_children; i++) {
		struct ex_tree *c = &step->children[i];
		if (!c->is_leaf || !c->leaf.name || c->leaf.value.type != EX_STRING || !c->leaf.value.s)
			continue;
		if (is_filter_type_leaf_name(c->leaf.name->text, (size_t)c->leaf.name->size))
			return classify_filter_step_kind(c->leaf.value.s->text, (size_t)c->leaf.value.s->size);
	}
	return KIWI_FILTER_UNKNOWN;
}

static float kiwi_clampf(float v, float lo, float hi)
{
	if (!isfinite(v))
		return lo;
	return v < lo ? lo : (v > hi ? hi : v);
}

static void kiwi_pcm_trim_tail(struct kiwi_pcm *pcm, uint_least32_t min_frames)
{
	if (!pcm || !pcm->samples || pcm->frames <= min_frames)
		return;
	uint_least32_t end = pcm->frames;
	while (end > min_frames) {
		float l = fabsf(pcm->samples[(size_t)(end - 1) * 2u]);
		float r = fabsf(pcm->samples[(size_t)(end - 1) * 2u + 1u]);
		if (l > 1e-4f || r > 1e-4f)
			break;
		end--;
	}
	pcm->frames = end;
}

static void kiwi_dsp_biquad(struct kiwi_pcm *pcm, double b0, double b1, double b2,
		double a0, double a1, double a2)
{
	if (!pcm->samples || !pcm->frames || fabs(a0) < 1e-12)
		return;
	double inv = 1.0 / a0;
	b0 *= inv; b1 *= inv; b2 *= inv;
	a1 *= inv; a2 *= inv;
	double z1[2] = { 0.0, 0.0 };
	double z2[2] = { 0.0, 0.0 };
	for (uint_least32_t i = 0; i < pcm->frames; i++) {
		for (int c = 0; c < 2; c++) {
			double x = pcm->samples[(size_t)i * 2u + (size_t)c];
			double y = b0 * x + z1[c];
			z1[c] = b1 * x - a1 * y + z2[c];
			z2[c] = b2 * x - a2 * y;
			pcm->samples[(size_t)i * 2u + (size_t)c] = (float)y;
		}
	}
}

static void kiwi_dsp_lpf(struct kiwi_pcm *pcm, float freq, float q)
{
	double sr = (double)pcm->samplerate;
	double f = kiwi_clampf(freq, 20.0f, (float)(sr * 0.45));
	double qv = kiwi_clampf(q, 0.1f, 20.0f);
	double w0 = 2.0 * M_PI * f / sr;
	double cs = cos(w0), sn = sin(w0);
	double alpha = sn / (2.0 * qv);
	kiwi_dsp_biquad(pcm, (1.0 - cs) * 0.5, 1.0 - cs, (1.0 - cs) * 0.5,
			1.0 + alpha, -2.0 * cs, 1.0 - alpha);
}

static void kiwi_dsp_hpf(struct kiwi_pcm *pcm, float freq, float q)
{
	double sr = (double)pcm->samplerate;
	double f = kiwi_clampf(freq, 20.0f, (float)(sr * 0.45));
	double qv = kiwi_clampf(q, 0.1f, 20.0f);
	double w0 = 2.0 * M_PI * f / sr;
	double cs = cos(w0), sn = sin(w0);
	double alpha = sn / (2.0 * qv);
	kiwi_dsp_biquad(pcm, (1.0 + cs) * 0.5, -(1.0 + cs), (1.0 + cs) * 0.5,
			1.0 + alpha, -2.0 * cs, 1.0 - alpha);
}

static void kiwi_dsp_bpf(struct kiwi_pcm *pcm, float freq, float bandwidth)
{
	double sr = (double)pcm->samplerate;
	double f = kiwi_clampf(freq, 20.0f, (float)(sr * 0.45));
	double bw = kiwi_clampf(bandwidth, 0.05f, 8.0f);
	double w0 = 2.0 * M_PI * f / sr;
	double cs = cos(w0), sn = sin(w0);
	double alpha = sn * sinh((log(2.0) * 0.5) * bw * w0 / (sn > 1e-6 ? sn : 1e-6));
	kiwi_dsp_biquad(pcm, alpha, 0.0, -alpha, 1.0 + alpha, -2.0 * cs, 1.0 - alpha);
}

static void kiwi_dsp_eq(struct kiwi_pcm *pcm, float freq, float q, float ratio)
{
	double sr = (double)pcm->samplerate;
	double f = kiwi_clampf(freq, 20.0f, (float)(sr * 0.45));
	double qv = kiwi_clampf(q, 0.1f, 20.0f);
	double a = sqrt(kiwi_clampf(ratio, 1e-4f, 100.0f));
	double w0 = 2.0 * M_PI * f / sr;
	double cs = cos(w0), sn = sin(w0);
	double alpha = sn / (2.0 * qv);
	kiwi_dsp_biquad(pcm, 1.0 + alpha * a, -2.0 * cs, 1.0 - alpha * a,
			1.0 + alpha / a, -2.0 * cs, 1.0 - alpha / a);
}

static void kiwi_dsp_gain(struct kiwi_pcm *pcm, float ratio)
{
	if (!isfinite(ratio) || fabsf(ratio - 1.0f) < 1e-6f)
		return;
	size_t n = (size_t)pcm->frames * 2u;
	for (size_t i = 0; i < n; i++)
		pcm->samples[i] *= ratio;
}

static void kiwi_dsp_clip(struct kiwi_pcm *pcm, float ratio)
{
	float thr = fabsf(kiwi_clampf(ratio, 1e-5f, 16.0f));
	size_t n = (size_t)pcm->frames * 2u;
	for (size_t i = 0; i < n; i++) {
		if (pcm->samples[i] > thr) pcm->samples[i] = thr;
		else if (pcm->samples[i] < -thr) pcm->samples[i] = -thr;
	}
}

static void kiwi_dsp_limit(struct kiwi_pcm *pcm, float ratio, int return_ms)
{
	float thr = fabsf(kiwi_clampf(ratio, 1e-5f, 16.0f));
	float rel = 0.0f;
	if (return_ms > 0 && pcm->samplerate > 0)
		rel = expf(-1.0f / ((float)pcm->samplerate * ((float)return_ms * 0.001f)));
	float env = 0.0f;
	for (uint_least32_t i = 0; i < pcm->frames; i++) {
		float l = pcm->samples[(size_t)i * 2u];
		float r = pcm->samples[(size_t)i * 2u + 1u];
		float pk = fabsf(l) > fabsf(r) ? fabsf(l) : fabsf(r);
		env = pk > env ? pk : (env * rel + pk * (1.0f - rel));
		if (env > thr) {
			float g = thr / env;
			l *= g;
			r *= g;
		}
		if (l > thr) l = thr; else if (l < -thr) l = -thr;
		if (r > thr) r = thr; else if (r < -thr) r = -thr;
		pcm->samples[(size_t)i * 2u] = l;
		pcm->samples[(size_t)i * 2u + 1u] = r;
	}
}

static bool kiwi_dsp_speed(struct kiwi_pcm *pcm, float ratio)
{
	float r = kiwi_clampf(ratio, 0.1f, 8.0f);
	if (fabsf(r - 1.0f) < 1e-4f || pcm->frames < 2)
		return true;
	double out_d = (double)pcm->frames / (double)r;
	if (out_d < 1.0) out_d = 1.0;
	if (out_d > (double)KIWI_FILTER_MAX_FRAMES) out_d = (double)KIWI_FILTER_MAX_FRAMES;
	uint_least32_t out_frames = (uint_least32_t)llround(out_d);
	if (out_frames == 0) out_frames = 1;
	float *out = malloc((size_t)out_frames * 2u * sizeof(float));
	if (!out)
		return false;
	for (uint_least32_t i = 0; i < out_frames; i++) {
		double src = (double)i * (double)r;
		uint_least32_t idx = (uint_least32_t)src;
		float frac = (float)(src - (double)idx);
		if (idx >= pcm->frames - 1) {
			out[(size_t)i * 2u] = pcm->samples[(size_t)(pcm->frames - 1) * 2u];
			out[(size_t)i * 2u + 1u] = pcm->samples[(size_t)(pcm->frames - 1) * 2u + 1u];
		} else {
			out[(size_t)i * 2u] = pcm->samples[(size_t)idx * 2u] * (1.0f - frac)
				+ pcm->samples[(size_t)(idx + 1) * 2u] * frac;
			out[(size_t)i * 2u + 1u] = pcm->samples[(size_t)idx * 2u + 1u] * (1.0f - frac)
				+ pcm->samples[(size_t)(idx + 1) * 2u + 1u] * frac;
		}
	}
	free(pcm->samples);
	pcm->samples = out;
	pcm->frames = out_frames;
	return true;
}

static bool kiwi_dsp_timestretch(struct kiwi_pcm *pcm, float ratio, int win_width, int fade_width)
{
	/* ratio < 1.0 shortens/speeds up; ratio > 1.0 lengthens/slows down (pitch preserved). */
	float r = kiwi_clampf(ratio, 0.1f, 8.0f);
	if (fabsf(r - 1.0f) < 1e-4f || pcm->frames < 16)
		return true;
	double out_d = (double)pcm->frames * (double)r;
	if (out_d < 1.0) out_d = 1.0;
	if (out_d > (double)KIWI_FILTER_MAX_FRAMES) out_d = (double)KIWI_FILTER_MAX_FRAMES;
	uint_least32_t out_frames = (uint_least32_t)llround(out_d);
	if (out_frames == 0) out_frames = 1;

	uint_least32_t win = (uint_least32_t)(win_width > 0 ? win_width : 2048);
	if (win < 256) win = 256;
	if (win > 8192) win = 8192;
	if (win > pcm->frames) win = pcm->frames;
	if (win < 16)
		return kiwi_dsp_speed(pcm, 1.0f / r);

	uint_least32_t ov = (uint_least32_t)(fade_width > 0 ? fade_width : (int)(win / 2));
	if (ov > win / 2) ov = win / 2;
	if (ov < 8) ov = win / 4;
	if (ov < 4) ov = 4;
	uint_least32_t hs = win - ov;
	if (hs == 0) hs = 1;

	float *out = calloc((size_t)out_frames * 2u, sizeof(float));
	float *wsum = calloc((size_t)out_frames, sizeof(float));
	float *window = malloc((size_t)win * sizeof(float));
	if (!out || !wsum || !window) {
		free(out); free(wsum); free(window);
		return false;
	}
	for (uint_least32_t k = 0; k < win; k++) {
		if (k < ov)
			window[k] = 0.5f * (1.0f - cosf((float)M_PI * (float)k / (float)ov));
		else if (k >= win - ov)
			window[k] = 0.5f * (1.0f - cosf((float)M_PI * (float)(win - 1 - k) / (float)ov));
		else
			window[k] = 1.0f;
	}

	uint_least32_t tol = ov / 2;
	if (tol > 128) tol = 128;
	uint_least32_t prev_in = 0;
	for (uint_least32_t out_pos = 0; out_pos < out_frames; out_pos += hs) {
		int64_t ideal = (int64_t)llround((double)out_pos / (double)r);
		if (ideal < 0) ideal = 0;
		if ((uint64_t)ideal + win > pcm->frames)
			ideal = pcm->frames > win ? (int64_t)(pcm->frames - win) : 0;

		uint_least32_t best_in = (uint_least32_t)ideal;
		if (out_pos > 0 && prev_in + hs + ov <= pcm->frames && tol >= 4) {
			uint_least32_t ref_pos = prev_in + hs;
			uint_least32_t cmp_len = ov < 128 ? ov : 128;
			double best_score = -1e30;
			int64_t lo = ideal - (int64_t)tol;
			int64_t hi = ideal + (int64_t)tol;
			if (lo < 0) lo = 0;
			if (hi + (int64_t)win > (int64_t)pcm->frames)
				hi = (int64_t)pcm->frames - (int64_t)win;
			for (int64_t cand = lo; cand <= hi; cand += 4) {
				double num = 0.0, e1 = 1e-12, e2 = 1e-12;
				for (uint_least32_t k = 0; k < cmp_len; k += 2) {
					float a = pcm->samples[(size_t)(ref_pos + k) * 2u]
						+ pcm->samples[(size_t)(ref_pos + k) * 2u + 1u];
					float b = pcm->samples[(size_t)((uint_least32_t)cand + k) * 2u]
						+ pcm->samples[(size_t)((uint_least32_t)cand + k) * 2u + 1u];
					num += (double)a * (double)b;
					e1 += (double)a * (double)a;
					e2 += (double)b * (double)b;
				}
				double score = num / sqrt(e1 * e2);
				if (score > best_score) {
					best_score = score;
					best_in = (uint_least32_t)cand;
				}
			}
		}

		for (uint_least32_t k = 0; k < win && out_pos + k < out_frames && best_in + k < pcm->frames; k++) {
			float w = window[k];
			out[(size_t)(out_pos + k) * 2u] += pcm->samples[(size_t)(best_in + k) * 2u] * w;
			out[(size_t)(out_pos + k) * 2u + 1u] += pcm->samples[(size_t)(best_in + k) * 2u + 1u] * w;
			wsum[out_pos + k] += w;
		}
		prev_in = best_in;
	}

	for (uint_least32_t i = 0; i < out_frames; i++) {
		if (wsum[i] > 1e-5f) {
			float inv = 1.0f / wsum[i];
			out[(size_t)i * 2u] *= inv;
			out[(size_t)i * 2u + 1u] *= inv;
		}
	}
	free(wsum);
	free(window);
	free(pcm->samples);
	pcm->samples = out;
	pcm->frames = out_frames;
	return true;
}

static bool kiwi_dsp_pitchshift(struct kiwi_pcm *pcm, float stretch, int win_width, int fade_width)
{
	float s = kiwi_clampf(stretch, 0.25f, 4.0f);
	if (fabsf(s - 1.0f) < 1e-4f || pcm->frames < 16)
		return true;
	uint_least32_t orig_frames = pcm->frames;
	if ((double)orig_frames * (double)s > (double)KIWI_FILTER_MAX_FRAMES)
		return false;
	if (!kiwi_dsp_timestretch(pcm, s, win_width, fade_width))
		return false;
	if (!kiwi_dsp_speed(pcm, s))
		return false;
	/* Match original length cleanly if rounding differed by a sample. */
	if (pcm->frames > orig_frames)
		pcm->frames = orig_frames;
	return true;
}

static bool kiwi_dsp_allpass(struct kiwi_pcm *pcm, int delay_ms, float a)
{
	if (!pcm->samples || !pcm->frames || delay_ms <= 0)
		return true;
	uint_least32_t d = (uint_least32_t)llround((double)pcm->samplerate * (double)delay_ms * 0.001);
	if (d < 1) d = 1;
	if (d > (uint_least32_t)(pcm->samplerate * 2)) d = (uint_least32_t)(pcm->samplerate * 2);
	float g = kiwi_clampf(a, -0.95f, 0.95f);
	float *xbuf = calloc((size_t)d * 2u, sizeof(float));
	float *ybuf = calloc((size_t)d * 2u, sizeof(float));
	if (!xbuf || !ybuf) {
		free(xbuf); free(ybuf);
		return false;
	}
	uint_least32_t pos = 0;
	for (uint_least32_t i = 0; i < pcm->frames; i++) {
		for (int c = 0; c < 2; c++) {
			size_t idx = (size_t)i * 2u + (size_t)c;
			size_t didx = (size_t)pos * 2u + (size_t)c;
			float x = pcm->samples[idx];
			float y = -g * x + xbuf[didx] + g * ybuf[didx];
			xbuf[didx] = x;
			ybuf[didx] = y;
			pcm->samples[idx] = y;
		}
		if (++pos >= d) pos = 0;
	}
	free(xbuf);
	free(ybuf);
	return true;
}

static uint_least32_t kiwi_comb_tail_frames(uint_least32_t delay, float fb, int sr)
{
	uint_least32_t max_tail = (uint_least32_t)llround((double)sr * KIWI_FILTER_MAX_TAIL_SEC);
	float afb = fabsf(fb);
	if (afb < 0.01f)
		return delay < max_tail ? delay : max_tail;
	if (afb > 0.98f) afb = 0.98f;
	double reps = log(1e-3) / log((double)afb);
	double tail = ceil(reps) * (double)delay;
	if (tail > (double)max_tail) tail = (double)max_tail;
	return (uint_least32_t)tail;
}

static bool kiwi_dsp_comb(struct kiwi_pcm *pcm, int delay_ms, float in_ratio, float fb_ratio)
{
	if (!pcm->samples || !pcm->frames || delay_ms <= 0)
		return true;
	uint_least32_t d = (uint_least32_t)llround((double)pcm->samplerate * (double)delay_ms * 0.001);
	if (d < 1) d = 1;
	if (d > (uint_least32_t)(pcm->samplerate * 2)) d = (uint_least32_t)(pcm->samplerate * 2);
	float fb = kiwi_clampf(fb_ratio, -0.98f, 0.98f);
	float inr = kiwi_clampf(in_ratio, -8.0f, 8.0f);
	uint_least32_t tail = kiwi_comb_tail_frames(d, fb, pcm->samplerate);
	uint_least32_t out_frames = pcm->frames + tail;
	if (out_frames > KIWI_FILTER_MAX_FRAMES) out_frames = KIWI_FILTER_MAX_FRAMES;

	float *out = calloc((size_t)out_frames * 2u, sizeof(float));
	float *dbuf = calloc((size_t)d * 2u, sizeof(float));
	if (!out || !dbuf) {
		free(out); free(dbuf);
		return false;
	}
	uint_least32_t pos = 0;
	for (uint_least32_t i = 0; i < out_frames; i++) {
		for (int c = 0; c < 2; c++) {
			float x = i < pcm->frames ? pcm->samples[(size_t)i * 2u + (size_t)c] : 0.0f;
			size_t didx = (size_t)pos * 2u + (size_t)c;
			float y = inr * x + fb * dbuf[didx];
			dbuf[didx] = y;
			out[(size_t)i * 2u + (size_t)c] = y;
		}
		if (++pos >= d) pos = 0;
	}
	free(dbuf);
	free(pcm->samples);
	pcm->samples = out;
	pcm->frames = out_frames;
	return true;
}

static bool kiwi_dsp_multicomb(struct kiwi_pcm *pcm, const int *tap_l, size_t nl,
		const int *tap_r, size_t nr, float in_ratio, float fb_ratio)
{
	if (!pcm->samples || !pcm->frames || (nl == 0 && nr == 0))
		return true;
	float fb = kiwi_clampf(fb_ratio, -0.98f, 0.98f);
	float inr = kiwi_clampf(in_ratio, -8.0f, 8.0f);
	uint_least32_t max_d = 1;
	for (size_t k = 0; k < nl; k++) {
		if (tap_l[k] > 0) {
			uint_least32_t d = (uint_least32_t)llround((double)pcm->samplerate * tap_l[k] * 0.001);
			if (d > max_d) max_d = d;
		}
	}
	for (size_t k = 0; k < nr; k++) {
		if (tap_r[k] > 0) {
			uint_least32_t d = (uint_least32_t)llround((double)pcm->samplerate * tap_r[k] * 0.001);
			if (d > max_d) max_d = d;
		}
	}
	uint_least32_t max_cap = (uint_least32_t)(pcm->samplerate * 2);
	if (max_d > max_cap) max_d = max_cap;
	uint_least32_t tail = kiwi_comb_tail_frames(max_d, fb, pcm->samplerate);
	uint_least32_t out_frames = pcm->frames + tail;
	if (out_frames > KIWI_FILTER_MAX_FRAMES) out_frames = KIWI_FILTER_MAX_FRAMES;

	float *out = calloc((size_t)out_frames * 2u, sizeof(float));
	if (!out)
		return false;

	const int *taps[2] = { tap_l, tap_r };
	size_t n_taps[2] = { nl, nr };
	for (int c = 0; c < 2; c++) {
		if (n_taps[c] == 0) {
			for (uint_least32_t i = 0; i < pcm->frames; i++)
				out[(size_t)i * 2u + (size_t)c] = pcm->samples[(size_t)i * 2u + (size_t)c];
			continue;
		}
		float norm = 1.0f / (float)n_taps[c];
		for (size_t t = 0; t < n_taps[c]; t++) {
			if (taps[c][t] <= 0)
				continue;
			uint_least32_t d = (uint_least32_t)llround((double)pcm->samplerate * taps[c][t] * 0.001);
			if (d < 1) d = 1;
			if (d > max_cap) d = max_cap;
			float *dbuf = calloc((size_t)d, sizeof(float));
			if (!dbuf) {
				free(out);
				return false;
			}
			uint_least32_t pos = 0;
			for (uint_least32_t i = 0; i < out_frames; i++) {
				float x = i < pcm->frames ? pcm->samples[(size_t)i * 2u + (size_t)c] : 0.0f;
				float y = inr * x + fb * dbuf[pos];
				dbuf[pos] = y;
				out[(size_t)i * 2u + (size_t)c] += y * norm;
				if (++pos >= d) pos = 0;
			}
			free(dbuf);
		}
	}
	free(pcm->samples);
	pcm->samples = out;
	pcm->frames = out_frames;
	return true;
}

static bool kiwi_dsp_multitap(struct kiwi_pcm *pcm, const int *tap_l, size_t nl,
		const int *tap_r, size_t nr, float in_ratio, float delay_ratio)
{
	if (!pcm->samples || !pcm->frames)
		return true;
	uint_least32_t max_cap = (uint_least32_t)(pcm->samplerate * 2);
	uint_least32_t dl[16], dr[16];
	size_t cl = 0, cr = 0;
	uint_least32_t max_d = 0;
	for (size_t k = 0; k < nl && cl < 16; k++) {
		if (tap_l[k] > 0) {
			uint_least32_t d = (uint_least32_t)llround((double)pcm->samplerate * tap_l[k] * 0.001);
			if (d > max_cap) d = max_cap;
			dl[cl++] = d;
			if (d > max_d) max_d = d;
		}
	}
	for (size_t k = 0; k < nr && cr < 16; k++) {
		if (tap_r[k] > 0) {
			uint_least32_t d = (uint_least32_t)llround((double)pcm->samplerate * tap_r[k] * 0.001);
			if (d > max_cap) d = max_cap;
			dr[cr++] = d;
			if (d > max_d) max_d = d;
		}
	}
	uint_least32_t out_frames = pcm->frames + max_d;
	if (out_frames > KIWI_FILTER_MAX_FRAMES) out_frames = KIWI_FILTER_MAX_FRAMES;
	float *out = calloc((size_t)out_frames * 2u, sizeof(float));
	if (!out)
		return false;
	for (uint_least32_t i = 0; i < out_frames; i++) {
		float l = (i < pcm->frames ? pcm->samples[(size_t)i * 2u] : 0.0f) * in_ratio;
		float r = (i < pcm->frames ? pcm->samples[(size_t)i * 2u + 1u] : 0.0f) * in_ratio;
		for (size_t k = 0; k < cl; k++) {
			if (i >= dl[k] && i - dl[k] < pcm->frames)
				l += pcm->samples[(size_t)(i - dl[k]) * 2u] * delay_ratio;
		}
		for (size_t k = 0; k < cr; k++) {
			if (i >= dr[k] && i - dr[k] < pcm->frames)
				r += pcm->samples[(size_t)(i - dr[k]) * 2u + 1u] * delay_ratio;
		}
		out[(size_t)i * 2u] = l;
		out[(size_t)i * 2u + 1u] = r;
	}
	free(pcm->samples);
	pcm->samples = out;
	pcm->frames = out_frames;
	return true;
}

static bool kiwi_filter_apply_chain(struct kiwi_pcm *pcm, struct ex_tree *chain, int depth);

static bool kiwi_pcm_clone(const struct kiwi_pcm *src, struct kiwi_pcm *dst)
{
	dst->frames = src->frames;
	dst->samplerate = src->samplerate;
	dst->samples = malloc((size_t)src->frames * 2u * sizeof(float));
	if (!dst->samples)
		return false;
	memcpy(dst->samples, src->samples, (size_t)src->frames * 2u * sizeof(float));
	return true;
}

static bool kiwi_dsp_reverb(struct kiwi_pcm *pcm, struct ex_tree *step, bool with_er, int depth)
{
	float wet_ratio = kiwi_filter_get_float(step, "reverbSignalRatio", 0.2f);
	int pre_delay_ms = kiwi_filter_get_int(step, "preDelay", 0);
	struct ex_tree *rev_chain = kiwi_filter_find_child(step, "reverb");
	struct ex_tree *er_chain = with_er ? kiwi_filter_find_child(step, "earlyReflection") : NULL;
	if (!rev_chain && !er_chain)
		return true;

	uint_least32_t orig_frames = pcm->frames;
	struct kiwi_pcm er_pcm = {0};
	if (er_chain && !er_chain->is_leaf) {
		if (!kiwi_pcm_clone(pcm, &er_pcm))
			return false;
		if (!kiwi_filter_apply_chain(&er_pcm, er_chain, depth + 1)) {
			free(er_pcm.samples);
			return false;
		}
	}

	struct kiwi_pcm rev_pcm = {0};
	uint_least32_t pre_frames = 0;
	if (pre_delay_ms > 0) {
		pre_frames = (uint_least32_t)llround((double)pcm->samplerate * (double)pre_delay_ms * 0.001);
		uint_least32_t max_pre = (uint_least32_t)(pcm->samplerate * 2);
		if (pre_frames > max_pre) pre_frames = max_pre;
	}
	if (rev_chain && !rev_chain->is_leaf) {
		if (!kiwi_pcm_clone(pcm, &rev_pcm)) {
			free(er_pcm.samples);
			return false;
		}
		if (!kiwi_filter_apply_chain(&rev_pcm, rev_chain, depth + 1)) {
			free(er_pcm.samples);
			free(rev_pcm.samples);
			return false;
		}
	}

	uint_least32_t out_frames = pcm->frames;
	if (er_pcm.samples && er_pcm.frames > out_frames)
		out_frames = er_pcm.frames;
	if (rev_pcm.samples && rev_pcm.frames + pre_frames > out_frames)
		out_frames = rev_pcm.frames + pre_frames;
	if (out_frames > KIWI_FILTER_MAX_FRAMES)
		out_frames = KIWI_FILTER_MAX_FRAMES;

	float *out = calloc((size_t)out_frames * 2u, sizeof(float));
	if (!out) {
		free(er_pcm.samples);
		free(rev_pcm.samples);
		return false;
	}
	for (uint_least32_t i = 0; i < out_frames; i++) {
		float l = i < pcm->frames ? pcm->samples[(size_t)i * 2u] : 0.0f;
		float r = i < pcm->frames ? pcm->samples[(size_t)i * 2u + 1u] : 0.0f;
		if (er_pcm.samples && i < er_pcm.frames) {
			l += er_pcm.samples[(size_t)i * 2u];
			r += er_pcm.samples[(size_t)i * 2u + 1u];
		}
		if (rev_pcm.samples && i >= pre_frames && i - pre_frames < rev_pcm.frames) {
			l += rev_pcm.samples[(size_t)(i - pre_frames) * 2u] * wet_ratio;
			r += rev_pcm.samples[(size_t)(i - pre_frames) * 2u + 1u] * wet_ratio;
		}
		out[(size_t)i * 2u] = l;
		out[(size_t)i * 2u + 1u] = r;
	}
	free(er_pcm.samples);
	free(rev_pcm.samples);
	free(pcm->samples);
	pcm->samples = out;
	pcm->frames = out_frames;
	kiwi_pcm_trim_tail(pcm, orig_frames);
	return true;
}

static bool kiwi_dsp_pitch_composite(struct kiwi_pcm *pcm, struct ex_tree *step, bool dual, int depth)
{
	float dry_ratio = kiwi_filter_get_float(step, "ratio", 0.0f);
	float r1 = dual ? kiwi_filter_get_float(step, "ratio1", 1.0f) : 1.0f;
	float r2 = dual ? kiwi_filter_get_float(step, "ratio2", 0.0f) : 0.0f;
	struct ex_tree *c1 = kiwi_filter_find_child(step, dual ? "pitch1" : "pitchShift");
	struct ex_tree *c2 = dual ? kiwi_filter_find_child(step, "pitch2") : NULL;
	struct ex_tree *clip_c = dual ? NULL : kiwi_filter_find_child(step, "clip");

	struct kiwi_pcm p1 = {0}, p2 = {0};
	if (c1 && !c1->is_leaf) {
		if (!kiwi_pcm_clone(pcm, &p1))
			return false;
		if (!kiwi_filter_apply_chain(&p1, c1, depth + 1)) {
			free(p1.samples);
			return false;
		}
		if (clip_c && !clip_c->is_leaf)
			kiwi_filter_apply_chain(&p1, clip_c, depth + 1);
	}
	if (c2 && !c2->is_leaf) {
		if (!kiwi_pcm_clone(pcm, &p2)) {
			free(p1.samples);
			return false;
		}
		if (!kiwi_filter_apply_chain(&p2, c2, depth + 1)) {
			free(p1.samples);
			free(p2.samples);
			return false;
		}
	}
	for (uint_least32_t i = 0; i < pcm->frames; i++) {
		float l = pcm->samples[(size_t)i * 2u] * dry_ratio;
		float r = pcm->samples[(size_t)i * 2u + 1u] * dry_ratio;
		if (p1.samples && i < p1.frames) {
			l += p1.samples[(size_t)i * 2u] * r1;
			r += p1.samples[(size_t)i * 2u + 1u] * r1;
		}
		if (p2.samples && i < p2.frames) {
			l += p2.samples[(size_t)i * 2u] * r2;
			r += p2.samples[(size_t)i * 2u + 1u] * r2;
		}
		pcm->samples[(size_t)i * 2u] = l;
		pcm->samples[(size_t)i * 2u + 1u] = r;
	}
	free(p1.samples);
	free(p2.samples);
	return true;
}

static bool kiwi_filter_apply_step(struct kiwi_pcm *pcm, struct ex_tree *step, int depth)
{
	if (!step || step->is_leaf || depth > KIWI_FILTER_MAX_DEPTH)
		return true;
	enum kiwi_filter_step_kind kind = kiwi_filter_step_type(step);
	switch (kind) {
	case KIWI_FILTER_SPEED:
		return kiwi_dsp_speed(pcm, kiwi_filter_get_float(step, "ratio", 1.0f));
	case KIWI_FILTER_TIMESTRETCH:
		return kiwi_dsp_timestretch(pcm,
			kiwi_filter_get_float(step, "ratio", 1.0f),
			kiwi_filter_get_int(step, "windowWidth", 2048),
			kiwi_filter_get_int(step, "fadeWidth", 1024));
	case KIWI_FILTER_LPF:
		kiwi_dsp_lpf(pcm,
			kiwi_filter_get_float(step, "freq", 4000.0f),
			kiwi_filter_get_float(step, "qFactor", 0.707f));
		return true;
	case KIWI_FILTER_HPF:
		kiwi_dsp_hpf(pcm,
			kiwi_filter_get_float(step, "freq", 200.0f),
			kiwi_filter_get_float(step, "qFactor", 0.707f));
		return true;
	case KIWI_FILTER_BPF:
		kiwi_dsp_bpf(pcm,
			kiwi_filter_get_float(step, "freq", 1500.0f),
			kiwi_filter_get_float(step, "bandwidth", 1.0f));
		return true;
	case KIWI_FILTER_EQ:
		kiwi_dsp_eq(pcm,
			kiwi_filter_get_float(step, "freq", 1000.0f),
			kiwi_filter_get_float(step, "qFactor", 1.0f),
			kiwi_filter_get_float(step, "ratio", 1.0f));
		return true;
	case KIWI_FILTER_GAIN:
		kiwi_dsp_gain(pcm, kiwi_filter_get_float(step, "ratio", 1.0f));
		return true;
	case KIWI_FILTER_CLIP:
		kiwi_dsp_clip(pcm, kiwi_filter_get_float(step, "ratio", 1.0f));
		return true;
	case KIWI_FILTER_LIMIT:
		kiwi_dsp_limit(pcm,
			kiwi_filter_get_float(step, "ratio", 0.95f),
			kiwi_filter_get_int(step, "returnTime", 10));
		return true;
	case KIWI_FILTER_ALLPASS:
		return kiwi_dsp_allpass(pcm,
			kiwi_filter_get_int(step, "delayTime", 10),
			kiwi_filter_get_float(step, "a", 0.5f));
	case KIWI_FILTER_COMB:
		return kiwi_dsp_comb(pcm,
			kiwi_filter_get_int(step, "delayTime", 50),
			kiwi_filter_get_float(step, "inputRatio", 0.6f),
			kiwi_filter_get_float(step, "feedbackRatio", 0.5f));
	case KIWI_FILTER_MULTICOMB: {
		int tl[16], tr[16];
		size_t nl = kiwi_filter_get_int_list(step, "tapL", tl, 16);
		size_t nr = kiwi_filter_get_int_list(step, "tapR", tr, 16);
		return kiwi_dsp_multicomb(pcm, tl, nl, tr, nr,
			kiwi_filter_get_float(step, "inputRatio", 0.5f),
			kiwi_filter_get_float(step, "feedbackRatio", 0.5f));
	}
	case KIWI_FILTER_MULTITAP: {
		int tl[16], tr[16];
		size_t nl = kiwi_filter_get_int_list(step, "tapL", tl, 16);
		size_t nr = kiwi_filter_get_int_list(step, "tapR", tr, 16);
		return kiwi_dsp_multitap(pcm, tl, nl, tr, nr,
			kiwi_filter_get_float(step, "inputRatio", 1.0f),
			kiwi_filter_get_float(step, "delaySignalRatio", 0.5f));
	}
	case KIWI_FILTER_REVERB:
		return kiwi_dsp_reverb(pcm, step, true, depth);
	case KIWI_FILTER_REVERB_NOER:
		return kiwi_dsp_reverb(pcm, step, false, depth);
	case KIWI_FILTER_PITCHSHIFT:
		return kiwi_dsp_pitchshift(pcm,
			kiwi_filter_get_float(step, "stretch", 1.0f),
			kiwi_filter_get_int(step, "windowWidth", 2048),
			kiwi_filter_get_int(step, "fadeWidth", 1024));
	case KIWI_FILTER_PITCH:
		return kiwi_dsp_pitch_composite(pcm, step, false, depth);
	case KIWI_FILTER_PITCHDUAL:
		return kiwi_dsp_pitch_composite(pcm, step, true, depth);
	default:
		return true;
	}
}

static bool kiwi_filter_apply_chain(struct kiwi_pcm *pcm, struct ex_tree *chain, int depth)
{
	if (!chain || chain->is_leaf || depth > KIWI_FILTER_MAX_DEPTH)
		return true;
	for (unsigned i = 0; i < chain->nr_children; i++) {
		if (!kiwi_filter_apply_step(pcm, &chain->children[i], depth))
			return false;
	}
	return true;
}

static char *kiwi_filter_cache_key(const char *sound_name, const char *filter_name)
{
	char *norm = sound_key_normalize(sound_name);
	size_t nlen = strlen(norm);
	size_t flen = strlen(filter_name);
	char *key = xmalloc(nlen + 1 + flen + 1);
	memcpy(key, norm, nlen);
	key[nlen] = '\x1f';
	memcpy(key + nlen + 1, filter_name, flen + 1);
	free(norm);
	return key;
}

static struct audio_pcm_buf *kiwi_filter_cache_get(const char *key,
		uint_least32_t *orig_frames_out, enum asset_type *asset_type_out)
{
	for (int i = 0; i < KIWI_FILTER_CACHE_MAX_ENTRIES; i++) {
		if (kiwi_filter_cache[i].key && strcmp(kiwi_filter_cache[i].key, key) == 0) {
			kiwi_filter_cache[i].last_use = ++kiwi_filter_cache_clock;
			if (orig_frames_out)
				*orig_frames_out = kiwi_filter_cache[i].orig_frames;
			if (asset_type_out)
				*asset_type_out = kiwi_filter_cache[i].asset_type;
			return audio_pcm_buf_ref(kiwi_filter_cache[i].pcm);
		}
	}
	return NULL;
}

static void kiwi_filter_cache_put(const char *key, struct audio_pcm_buf *pcm,
		uint_least32_t frames, uint_least32_t orig_frames, enum asset_type asset_type)
{
	size_t bytes = (size_t)frames * 2u * sizeof(float);
	if (bytes == 0 || bytes > KIWI_FILTER_CACHE_MAX_BYTES / 2u)
		return;
	int existing = -1;
	for (int i = 0; i < KIWI_FILTER_CACHE_MAX_ENTRIES; i++) {
		if (kiwi_filter_cache[i].key && strcmp(kiwi_filter_cache[i].key, key) == 0) {
			existing = i;
			break;
		}
	}
	if (existing >= 0) {
		kiwi_filter_cache_bytes -= kiwi_filter_cache[existing].bytes;
		free(kiwi_filter_cache[existing].key);
		audio_pcm_buf_unref(kiwi_filter_cache[existing].pcm);
		memset(&kiwi_filter_cache[existing], 0, sizeof(kiwi_filter_cache[existing]));
	}
	while (kiwi_filter_cache_bytes + bytes > KIWI_FILTER_CACHE_MAX_BYTES) {
		int victim = -1;
		uint64_t oldest = UINT64_MAX;
		for (int i = 0; i < KIWI_FILTER_CACHE_MAX_ENTRIES; i++) {
			if (kiwi_filter_cache[i].key && kiwi_filter_cache[i].last_use < oldest) {
				oldest = kiwi_filter_cache[i].last_use;
				victim = i;
			}
		}
		if (victim < 0)
			break;
		kiwi_filter_cache_bytes -= kiwi_filter_cache[victim].bytes;
		free(kiwi_filter_cache[victim].key);
		audio_pcm_buf_unref(kiwi_filter_cache[victim].pcm);
		memset(&kiwi_filter_cache[victim], 0, sizeof(kiwi_filter_cache[victim]));
	}
	int slot = -1;
	uint64_t oldest = UINT64_MAX;
	for (int i = 0; i < KIWI_FILTER_CACHE_MAX_ENTRIES; i++) {
		if (!kiwi_filter_cache[i].key) {
			slot = i;
			break;
		}
		if (kiwi_filter_cache[i].last_use < oldest) {
			oldest = kiwi_filter_cache[i].last_use;
			slot = i;
		}
	}
	if (slot < 0)
		return;
	if (kiwi_filter_cache[slot].key) {
		kiwi_filter_cache_bytes -= kiwi_filter_cache[slot].bytes;
		free(kiwi_filter_cache[slot].key);
		audio_pcm_buf_unref(kiwi_filter_cache[slot].pcm);
	}
	kiwi_filter_cache[slot].key = xstrdup(key);
	kiwi_filter_cache[slot].pcm = audio_pcm_buf_ref(pcm);
	kiwi_filter_cache[slot].orig_frames = orig_frames;
	kiwi_filter_cache[slot].asset_type = asset_type;
	kiwi_filter_cache[slot].bytes = bytes;
	kiwi_filter_cache[slot].last_use = ++kiwi_filter_cache_clock;
	kiwi_filter_cache_bytes += bytes;
}

static struct ex_tree *kiwi_filter_lookup_preset(const char *filter_name)
{
	if (!filter_name || !filter_name[0])
		return NULL;
	kiwi_filter_ensure_loaded();
	if (!kiwi_filter_root)
		return NULL;
	return kiwi_filter_find_child(kiwi_filter_root, filter_name);
}

static void kiwi_filter_warn_once(const char *filter_name)
{
	if (!filter_name || !filter_name[0])
		return;
	if (!kiwi_filter_warned)
		kiwi_filter_warned = ht_create(16);
	if (ht_get(kiwi_filter_warned, filter_name, NULL))
		return;
	ht_put(kiwi_filter_warned, filter_name, (void *)1);
	WARNING("Unknown sound filter preset: %s", display_sjis0(filter_name));
}

static struct audio_pcm_buf *kiwi_filter_try_cached(const char *sound_name, struct string *filter,
		uint_least32_t *orig_frames_out, enum asset_type *asset_type_out)
{
	if (!sound_name || !filter || filter->size <= 0)
		return NULL;
	kiwi_filter_ensure_loaded();
	if (!kiwi_filter_root)
		return NULL;
	char *key = kiwi_filter_cache_key(sound_name, filter->text);
	struct audio_pcm_buf *cached = kiwi_filter_cache_get(key, orig_frames_out, asset_type_out);
	free(key);
	return cached;
}

static void kiwi_filter_apply_to_channel(struct channel *channel, const char *sound_name,
		struct string *filter, enum asset_type asset_type)
{
	if (!channel || !sound_name || !filter || filter->size <= 0)
		return;
	struct ex_tree *preset = kiwi_filter_lookup_preset(filter->text);
	if (!preset || preset->is_leaf) {
		kiwi_filter_warn_once(filter->text);
		return;
	}
	struct kiwi_pcm pcm = {0};
	if (!channel_decode_all_stereo(channel, &pcm.samples, &pcm.frames, &pcm.samplerate,
			KIWI_FILTER_MAX_FRAMES)) {
		return;
	}
	uint_least32_t orig_frames = pcm.frames;
	if (!kiwi_filter_apply_chain(&pcm, preset, 0) || !pcm.samples || !pcm.frames) {
		free(pcm.samples);
		return;
	}
	struct audio_pcm_buf *buf = audio_pcm_buf_create(pcm.samples, pcm.frames, pcm.samplerate);
	if (!buf) {
		free(pcm.samples);
		return;
	}
	if (channel_attach_pcm_buf(channel, buf)) {
		char *key = kiwi_filter_cache_key(sound_name, filter->text);
		kiwi_filter_cache_put(key, buf, pcm.frames, orig_frames, asset_type);
		free(key);
	}
	audio_pcm_buf_unref(buf);
}
