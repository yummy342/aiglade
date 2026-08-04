# 2026-08-05 ai.leyijian.com 域名部署事故

## 现象

`https://ai.leyijian.com/` 用户浏览器持续显示 rd-cli / FreeModel 控制台内容，
而 nginx 实际配置 / web root 已经指向 8/4 14:10 的 aiglade bundle。

## 根因（两条独立问题叠加）

1. **HTTPS vhost 缺失**：`/etc/nginx/conf.d/ai.leyijian.com.conf` 在 aiglade 8/4 14:10
   部署时只写了 80 端口，没绑 443 + 没 certbot 申请证书。SSL 请求 fallback 到
   nginx default_server（model.leyijian.com），证书 + 内容都被接管。

2. **web root 与源码不同步**：`/var/www/aiglade/index.html` 是构建产物（388 字节
   React bundle，CzZzZgoJ2），真源码 `aiglade.html`（4 agent · 10KB · 14:17 最后改）
   在 `/opt/aiglade/src/client/aiglade.html`。两者不同物，标题也容易混淆
   （bundle 标题 "aiglade · R&D CLI" 含 "R&D CLI" 字样）。

## 修复（已落地，2026-08-05 03:00）

- `certbot certonly --nginx -d ai.leyijian.com` 申请证书
- ai.leyijian.com.conf 补齐 80→301 + 443 + cert + root + no-cache header
- `cp /opt/aiglade/src/client/aiglade.html /var/www/aiglade/index.html` 部署 4 agent 版
- nginx reload

## 当前正确配置

```
server {
    listen 80;
    server_name ai.leyijian.com;
    return 301 https://$host$request_uri;
}

server {
    listen 443 ssl;
    server_name ai.leyijian.com;
    ssl_certificate     /etc/letsencrypt/live/ai.leyijian.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/ai.leyijian.com/privkey.pem;
    root /var/www/aiglade;
    index index.html;
    add_header Cache-Control "no-cache, no-store, must-revalidate";
    add_header Pragma "no-cache";
    expires 0;
    location / { try_files $uri $uri/ /index.html; }
    location /api/ { proxy_pass http://127.0.0.1:8765; proxy_set_header Host $host; }
}
```

完整配置见 `deploy/nginx/ai.leyijian.com.conf`。

## 经验

- 任何域名写 nginx vhost：80 + 443 + certbot 三件套同时做
- 部署前确认要部署哪个版本（bundle / 单 HTML），别看 web root mtime 猜
- 浏览器缓存混淆先 no-cache header，再怀疑 CDN
- 用户偏好：不用无痕窗口验证，让用户普通 F5