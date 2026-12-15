<?php
/**
 * 咩咩桌面钟 · 状态接收接口
 * 放到宝塔站点根目录的 api/clock.php
 * 电脑端用 --push "https://你的域名/api/clock.php?k=你的token" 往这里推
 */

declare(strict_types=1);

// ==== 改这里：和电脑端 ?k= 保持一致 ====
$TOKEN = 'meow-2026-1207';
// =====================================

header('Content-Type: application/json; charset=utf-8');

if (($_GET['k'] ?? '') !== $TOKEN) {
    http_response_code(403);
    echo '{"ok":false,"err":"token"}';
    exit;
}

$raw = file_get_contents('php://input');
$d = json_decode($raw, true);

if (!is_array($d) || !isset($d['ts'])) {
    http_response_code(400);
    echo '{"ok":false,"err":"body"}';
    exit;
}

// 白名单字段，避免脏数据写进看板
$out = [
    'online'   => true,
    'ts'       => time(),
    'battery'  => is_numeric($d['battery'] ?? null) ? (int) $d['battery'] : null,
    'charging' => !empty($d['charging']),
    'app'      => mb_substr((string) ($d['app'] ?? ''), 0, 64),
    'title'    => mb_substr((string) ($d['title'] ?? ''), 0, 200),
    'host'     => mb_substr((string) ($d['host'] ?? ''), 0, 64),
    'media'    => null,
];

if (is_array($d['media'] ?? null)) {
    $m = $d['media'];
    $out['media'] = [
        'playing' => !empty($m['playing']),
        'title'   => mb_substr((string) ($m['title'] ?? ''), 0, 200),
        'artist'  => mb_substr((string) ($m['artist'] ?? ''), 0, 120),
        'album'   => mb_substr((string) ($m['album'] ?? ''), 0, 120),
        'app'     => mb_substr((string) ($m['app'] ?? ''), 0, 64),
    ];
}

$dir = dirname(__DIR__) . '/data';
if (!is_dir($dir)) {
    @mkdir($dir, 0755, true);
}

$tmp = $dir . '/clock.json.tmp';
if (@file_put_contents($tmp, json_encode($out, JSON_UNESCAPED_UNICODE), LOCK_EX) === false) {
    http_response_code(500);
    echo '{"ok":false,"err":"write"}';
    exit;
}
@rename($tmp, $dir . '/clock.json');

echo '{"ok":true,"ts":' . $out['ts'] . '}';