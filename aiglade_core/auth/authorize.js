#!/usr/bin/env node
/**
 * FreeModel 授权端点
 *
 * 流程：
 * 1. 用户访问 /authorize?callback=https://ai.leyijian.com/
 * 2. 检查用户是否已登录（cookie: fm_token）
 * 3. 已登录 → 从数据库获取用户的 API key → 跳转 callback?token=xxx
 * 4. 未登录 → 跳转到 FreeModel 登录页
 */

const http = require('http');
const mysql = require('mysql2/promise');
const url = require('url');

const PORT = process.env.AUTH_PORT || 3091;

// MySQL 连接（从环境变量读取）
const pool = mysql.createPool({
  host: process.env.DB_HOST || '127.0.0.1',
  port: parseInt(process.env.DB_PORT || '3308'),
  user: process.env.DB_USER || 'freemodel',
  password: process.env.DB_PASSWORD,
  database: process.env.DB_NAME || 'freemodel',
});

async function getUserKey(token) {
  try {
    const [rows] = await pool.execute(
      'SELECT api_key FROM user_keys WHERE token = ? LIMIT 1',
      [token]
    );
    return rows.length > 0 ? rows[0].api_key : null;
  } catch (e) {
    console.error('DB error:', e.message);
    return null;
  }
}

const server = http.createServer(async (req, res) => {
  const parsed = url.parse(req.url, true);

  if (parsed.pathname === '/authorize') {
    const callback = parsed.query.callback || 'https://ai.leyijian.com/';

    // 检查 cookie 中的 fm_token
    const cookies = (req.headers.cookie || '').split(';').reduce((acc, c) => {
      const [k, v] = c.trim().split('=');
      acc[k] = v;
      return acc;
    }, {});

    const fmToken = cookies.fm_token;

    if (fmToken) {
      // 已登录，获取用户的 API key
      const apiKey = await getUserKey(fmToken);

      if (apiKey) {
        // 跳转回 Aiglade，带 token
        const separator = callback.includes('?') ? '&' : '?';
        res.writeHead(302, {
          'Location': callback + separator + 'token=' + encodeURIComponent(apiKey)
        });
        res.end();
        return;
      }
    }

    // 未登录，跳转到 FreeModel 登录页
    const loginUrl = 'https://model.leyijian.com/fm-login-v2.html?redirect=' +
      encodeURIComponent(req.url);
    res.writeHead(302, { 'Location': loginUrl });
    res.end();

  } else {
    res.writeHead(404);
    res.end('Not Found');
  }
});

server.listen(PORT, () => {
  console.log(`Authorize server running on port ${PORT}`);
});
