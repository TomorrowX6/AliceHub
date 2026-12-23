/* ExHIBIT .gyu / .dlt decoders. The formats are described in exhibit/README.md. */
#include "exh_image.h"
#include <stdlib.h>
#include <string.h>

#define N 624
static uint32_t rd32(const uint8_t *p){ return p[0]|p[1]<<8|p[2]<<16|(uint32_t)p[3]<<24; }

/* The 1998 seeding of MT19937. Only the first 20 outputs are ever needed. */
static void shuffle(uint8_t *d, size_t n, uint32_t key){
    if (key==0xffffffffu || !n) return;
    uint32_t m[N], o[20];
    for (int i=0;i<N;i++){ uint32_t u=key&0xffff0000u; key=69069u*key+1; m[i]=u|key>>16; key=69069u*key+1; }
    for (int k=0;k<20;k++){
        uint32_t y=(m[k]&0x80000000u)|(m[k+1]&0x7fffffffu);
        y=m[k+397]^(y>>1)^((y&1)?0x9908b0dfu:0);
        y^=y>>11; y^=(y<<7)&0x9d2c5680u; y^=(y<<15)&0xefc60000u; o[k]=y^(y>>18);
    }
    for (int i=0;i<10;i++){ size_t a=o[2*i]%n,b=o[2*i+1]%n; uint8_t t=d[a]; d[a]=d[b]; d[b]=t; }
}
static int un_gyu(const uint8_t *d,size_t n,uint8_t *out,size_t size,size_t *used){
    size_t p=5,o=0; unsigned bits=0; int nb=0;
    if (n<5||!size) return -1;
    out[o++]=d[4];
#define BIT(v) do{ if(!nb){ if(p>=n) return -1; bits=d[p++]; nb=8; } v=(bits>>--nb)&1; }while(0)
    while(o<size){
        int b; BIT(b);
        if(b){ if(p>=n) return -1; out[o++]=d[p++]; continue; }
        size_t c,back; BIT(b);
        if(b){ if(p+1>=n) return -1; unsigned v=d[p]<<8|d[p+1]; p+=2; back=0x2000-(v>>3); c=v&7;
            if(c) c+=1; else { if(p>=n) return -1; c=d[p++]; if(!c) break; } }
        else { int h,l; BIT(h); BIT(l); c=1+(h<<1|l); if(p>=n) return -1; back=0x100-d[p++]; }
        if(back>o) return -2;
        for(c++; c&&o<size; c--,o++) out[o]=out[o-back];
    }
#undef BIT
    *used=p; return o==size?0:-3;
}
int exh_lzss(const uint8_t *d,size_t n,uint8_t *out,size_t size,size_t *used){
    uint8_t w[4096]={0}; unsigned wp=0xfee; size_t p=0,o=0;
    while(o<size&&p<n){
        unsigned c=d[p++];
        for(int b=0;b<8&&o<size&&p<n;b++){
            if(c>>b&1){ out[o++]=w[wp]=d[p++]; wp=(wp+1)&0xfff; }
            else { if(p+1>=n){ p=n; break; } unsigned at=d[p]|(d[p+1]&0xf0)<<4,l=(d[p+1]&15)+3; p+=2;
                for(;l&&o<size;l--){ uint8_t v=w[at]; at=(at+1)&0xfff; out[o++]=w[wp]=v; wp=(wp+1)&0xfff; } }
        }
    }
    *used=p; return o==size?0:-3;
}

int exh_gyu_info_read(const uint8_t *b,size_t n,exh_gyu_info *i){
    if(n<36||memcmp(b,"GYU\x1a",4)) return -1;
    i->flags=b[4]|b[5]<<8; i->mode=b[6]|b[7]<<8; i->key=rd32(b+8); i->bpp=rd32(b+12); i->w=rd32(b+16); i->h=rd32(b+20);
    i->data=rd32(b+24); i->alpha=rd32(b+28); i->colors=rd32(b+32);
    if(!i->w||!i->h||i->w>16384||i->h>16384||(i->bpp!=8&&i->bpp!=24&&i->bpp!=32)||i->colors>256) return -1;
    i->stride=(i->w*i->bpp/8+3)&~3u; i->alpha_stride=(i->w+3)&~3u;
    size_t p=36+4*(size_t)i->colors;
    return p<=n && i->data<=n-p && i->alpha<=n-p-i->data ? 0 : -1;
}

int exh_gyu_rgba(const uint8_t *b,size_t n,uint32_t table_key,uint8_t *rgba){
    exh_gyu_info i; if(exh_gyu_info_read(b,n,&i)) return -1;
    const uint8_t *pal=b+36,*src=pal+4*(size_t)i.colors,*as=src+i.data;
    size_t size=(size_t)i.stride*i.h,asize=(size_t)i.alpha_stride*i.h,used; int r;
    uint8_t *px=malloc(size),*al=i.alpha?malloc(asize):NULL,*d=malloc(i.data?i.data:1);
    if(!px||!d||(i.alpha&&!al)){ r=-4; goto done; }
    memcpy(d,src,i.data); shuffle(d,i.data,i.key?i.key:table_key);
    if(i.mode==0x100){ r=i.data>=size?0:-3; if(!r) memcpy(px,d,size); }
    else if(i.mode==0x800) r=un_gyu(d,i.data,px,size,&used);
    else r=exh_lzss(d,i.data,px,size,&used);
    if(r) goto done;
    if(al){ if(i.alpha==asize) memcpy(al,as,asize); else if((r=exh_lzss(as,i.alpha,al,asize,&used))) goto done; }
    for(uint32_t y=0;y<i.h;y++){
        const uint8_t *s=px+(size_t)i.stride*(i.h-1-y),*t=al?al+(size_t)i.alpha_stride*(i.h-1-y):NULL; uint8_t *o=rgba+(size_t)i.w*4*y;
        for(uint32_t x=0;x<i.w;x++,o+=4){
            if(i.bpp==8){ uint8_t v=s[x]; if(i.colors){ const uint8_t *q=pal+4*(v<i.colors?v:0); o[0]=q[2];o[1]=q[1];o[2]=q[0]; } else o[0]=o[1]=o[2]=v; }
            else { const uint8_t *q=s+x*(i.bpp/8); o[0]=q[2];o[1]=q[1];o[2]=q[0]; }
            o[3]=t?t[x]:255;
        }
    }
done:
    free(px); free(al); free(d); return r;
}

/* ---- .dlt ---- */
struct chunk { uint16_t type; uint32_t x,y,w,h,px,al; size_t at; };
struct exh_dlt { uint8_t *file; size_t size; uint32_t w,h,ms; struct chunk *c; int n; uint8_t pal[1024]; uint8_t *px,*al,*tmp; int has_alpha,now; };

exh_dlt *exh_dlt_open(const uint8_t *file,size_t size){
    if(size<36||rd32(file)!=0x103||rd32(file+28)!=0x544c44) return NULL;
    exh_dlt *d=calloc(1,sizeof *d); if(!d) return NULL;
    d->file=malloc(size); d->size=size; d->w=rd32(file+4); d->h=rd32(file+8); d->ms=rd32(file+20); d->now=-1;
    if(!d->file||!d->w||!d->h||d->w>16384||d->h>16384) goto bad;
    memcpy(d->file,file,size); const uint8_t *b=d->file; int cap=0;
    for(size_t p=32;p+8<=size;){
        uint16_t type=b[p]|b[p+1]<<8; unsigned kind=type&0xfff; struct chunk c={type,0,0,d->w,d->h,rd32(b+p+4),0,0}; size_t head=8;
        if(kind==0xe02){ if(c.px!=1024||size-p-8<1024) goto bad; memcpy(d->pal,b+p+8,1024); p+=8+1024; continue; }
        if(kind==0x200){
            head=type&0x4000?28:24; if(size-p<head) goto bad;
            c.x=rd32(b+p+8); c.y=rd32(b+p+12); c.w=rd32(b+p+16); c.h=rd32(b+p+20); if(type&0x4000) c.al=rd32(b+p+24);
        } else if(kind==0xd02){ if(type&0x4000){ head=12; if(size-p<head) goto bad; c.al=rd32(b+p+8); } }
        else if(kind!=4) goto bad;
        size_t left=size-p-head; if(c.px>left||c.al>left-c.px||c.x>d->w||c.w>d->w-c.x||c.y>d->h||c.h>d->h-c.y) goto bad;
        c.at=p+head; p=c.at+c.px+c.al; if(c.al) d->has_alpha=1;
        if(d->n==cap){ cap=cap?cap*2:64; struct chunk *q=realloc(d->c,cap*sizeof *q); if(!q) goto bad; d->c=q; }
        d->c[d->n++]=c;
    }
    size_t area=((size_t)d->w+3)*d->h; d->px=calloc(1,area); d->al=calloc(1,area); d->tmp=malloc(area);
    if(!d->n||!d->px||!d->al||!d->tmp) goto bad;
    return d;
bad: exh_dlt_close(d); return NULL;
}
void exh_dlt_close(exh_dlt *d){ if(d){ free(d->file); free(d->c); free(d->px); free(d->al); free(d->tmp); free(d); } }
int exh_dlt_width(const exh_dlt *d){ return (int)d->w; }
int exh_dlt_height(const exh_dlt *d){ return (int)d->h; }
int exh_dlt_frames(const exh_dlt *d){ return d->n; }
int exh_dlt_delay_ms(const exh_dlt *d){ return (int)d->ms; }

static int plane(exh_dlt *d,const struct chunk *c,const uint8_t *in,uint32_t n,uint8_t *to){
    size_t row=c->w,size=row*c->h,used; if(!size) return 0;
    if(c->type&0x1000&&n==size) memcpy(d->tmp,in,size);
    else if(exh_lzss(in,n,d->tmp,size,&used)){
        row=(c->w+3)&~3u; if(exh_lzss(in,n,d->tmp,row*c->h,&used)) return -3; /* rows padded to 4 bytes */
    }
    for(uint32_t y=0;y<c->h;y++) memcpy(to+(size_t)d->w*(c->y+y)+c->x,d->tmp+row*y,c->w);
    return 0;
}
int exh_dlt_rgba(exh_dlt *d,int n,uint8_t *rgba){
    if(n<0||n>=d->n) return -1;
    if(n<d->now) d->now=-1;
    while(d->now<n){
        const struct chunk *c=&d->c[++d->now]; if((c->type&0xfff)==4) continue;
        int r=plane(d,c,d->file+c->at,c->px,d->px); if(!r&&c->al) r=plane(d,c,d->file+c->at+c->px,c->al,d->al);
        if(r){ d->now=-1; return r; }
    }
    for(uint32_t y=0;y<d->h;y++){
        const uint8_t *s=d->px+(size_t)d->w*(d->h-1-y),*a=d->al+(size_t)d->w*(d->h-1-y); uint8_t *o=rgba+(size_t)d->w*4*y;
        for(uint32_t x=0;x<d->w;x++,o+=4){ const uint8_t *q=d->pal+4*s[x]; o[0]=q[2];o[1]=q[1];o[2]=q[0]; o[3]=d->has_alpha?a[x]:255; }
    }
    return 0;
}

void exh_premultiply(uint8_t *p,size_t n){
    for(;n--;p+=4){ unsigned a=p[3]; if(a==255) continue; for(int k=0;k<3;k++){ unsigned v=p[k]*a+128; p[k]=(uint8_t)((v+(v>>8))>>8); } }
}

void exh_wipe(const uint8_t *gray,size_t n,int at,int soft,uint8_t *rgba){
    uint8_t level[256];
    for(int g=0;g<256;g++){ int v=(at*(256+soft)/256-g)*255/soft; level[g]=(uint8_t)(v<0?0:v>255?255:v); }
    for(size_t i=0;i<n;i++) memset(rgba+i*4,level[gray[i]],4);
}
