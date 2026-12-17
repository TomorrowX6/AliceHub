import {
  ALICEHUB_RELEASES_API,
  ALICEHUB_REPO_URL,
  APP_BUILD_COMMIT,
  APP_VERSION_NAME,
  CancelToken,
  UpdateCheckResult,
  UpdateReleaseInfo
} from '../model/Types';
import { httpGetText, HttpTextResponse } from './HttpUtil';

interface RawGithubRelease {
  tag_name?: string;
  name?: string;
  body?: string;
  html_url?: string;
  published_at?: string;
}

export class UpdateCheckService {
  private static instance: UpdateCheckService | null = null;

  public static getInstance(): UpdateCheckService {
    if (UpdateCheckService.instance === null) {
      UpdateCheckService.instance = new UpdateCheckService();
    }
    return UpdateCheckService.instance;
  }

  public async checkLatestRelease(cancelToken?: CancelToken): Promise<UpdateCheckResult> {
    try {
      const resp: HttpTextResponse = await httpGetText(
        ALICEHUB_RELEASES_API,
        12000,
        2,
        'application/vnd.github+json',
        cancelToken
      );
      if (resp.statusCode !== 200) {
        return {
          status: 'failed',
          release: null,
          errorMessage: '无法连接 GitHub Release API (HTTP ' + resp.statusCode.toString() + ')'
        };
      }
      const raw: RawGithubRelease = JSON.parse(resp.body) as RawGithubRelease;
      const tag: string = raw.tag_name !== undefined ? raw.tag_name.trim() : '';
      if (tag.length === 0) {
        return {
          status: 'failed',
          release: null,
          errorMessage: '未找到有效的发布版本号'
        };
      }

      const title: string = raw.name !== undefined && raw.name.trim().length > 0
        ? raw.name.trim()
        : ('AliceHub ' + tag);
      const notes: string = raw.body !== undefined ? raw.body.trim() : '';
      const htmlUrl: string = raw.html_url !== undefined && raw.html_url.startsWith('https://')
        ? raw.html_url.trim()
        : (ALICEHUB_REPO_URL + '/releases/tag/' + encodeURIComponent(tag));
      const publishedAt: string = raw.published_at !== undefined ? raw.published_at.replace('T', ' ').substring(0, 16) : '';

      const release: UpdateReleaseInfo = {
        tag: tag,
        title: title,
        notes: notes,
        releaseUrl: htmlUrl,
        publishedAt: publishedAt
      };

      const shortTag: string = tag.toLowerCase().substring(0, 7);
      const localCommit: string = APP_BUILD_COMMIT.toLowerCase();
      const isSameVersion: boolean =
        (localCommit.length >= 7 && localCommit.startsWith(shortTag)) ||
        tag.toLowerCase() === APP_VERSION_NAME.toLowerCase();

      return {
        status: isSameVersion ? 'up_to_date' : 'update_available',
        release: release,
        errorMessage: ''
      };
    } catch (err) {
      const msg: string = err instanceof Error ? err.message : String(err);
      return {
        status: 'failed',
        release: null,
        errorMessage: msg
      };
    }
  }
}
