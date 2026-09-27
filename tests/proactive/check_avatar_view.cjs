// 개발용 렌더러 검증. 실제 VRM + 합성 WebSocket 입력, 카메라/음성은 사용하지 않는다.
const assert = require('node:assert/strict');
const path = require('node:path');
const fs = require('node:fs');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || 'playwright');

(async () => {
  const url = process.argv[2];
  if (!url) throw Error('검증할 로컬 아바타 페이지 URL을 인자로 지정하세요.');
  const output = path.resolve(__dirname, '../../proactive/docs/images');
  fs.mkdirSync(output, { recursive: true });
  const browser = await chromium.launch({ channel: 'msedge', headless: true });
  const errors = [], results = [];
  try {
    const page = await browser.newPage({ viewport: { width: 800, height: 480 } });
    let target = null, sendUpdates = true, channel;
    await page.routeWebSocket('**/ws*', socket => { channel = socket; });
    const timer = setInterval(() => {
      if (channel && sendUpdates) channel.send(JSON.stringify({
        type: 'avatar_state', target, looking: false, calibrating: false,
      }));
    }, 50);
    try {
      page.on('pageerror', error => errors.push(String(error)));
      await page.goto(url);
      await page.waitForFunction(() => window.avatarDiagnostics?.ready, {}, { timeout: 30000 });
      for (const [width, height] of [[800,480], [480,800], [480,320]]) {
        await page.setViewportSize({ width, height });
        await page.waitForTimeout(1500);
        const metrics = await page.evaluate(() => ({
          ...window.avatarDiagnostics,
          overflow: document.documentElement.scrollWidth > innerWidth || document.documentElement.scrollHeight > innerHeight,
        }));
        assert.equal(metrics.overflow, false);
        for (const id of ['calibrate','debug','quit','fullscreen']) {
          const box = await page.locator(`#${id}`).boundingBox();
          assert.ok(box && box.y >= 0 && box.y + box.height <= height, `${id} is clipped`);
        }
        await page.screenshot({ path: path.join(output, `avatar-face-${width}x${height}.png`) });
        results.push({ viewport: [width,height], fps: metrics.fps, framing: metrics.framing });
      }
      await page.setViewportSize({ width:800,height:480 });
      for (const [label, x] of [['right', .28], ['left', -.28]]) {
        target = [x,.06,.7];
        await page.waitForTimeout(1500);
        const motion = await page.evaluate(() => window.avatarDiagnostics.motion);
        assert.equal(Math.sign(motion.head[0]), Math.sign(x));
        assert.equal(Math.sign(motion.eye[0]), Math.sign(x));
        assert.ok(Math.abs(motion.vrmEyeYaw) <= 18);
        assert.ok(Math.abs(motion.vrmEyePitch) <= 12);
        await page.screenshot({ path:path.join(output, `avatar-face-${label}.png`) });
      }
      sendUpdates = false;
      await page.waitForTimeout(1800);
      const idle = await page.evaluate(() => window.avatarDiagnostics.motion);
      assert.equal(idle.fresh, false);
      assert.ok(Math.abs(idle.head[0]) < .02 && Math.abs(idle.eye[0]) < .02);
      assert.deepEqual(errors, []);
      console.log(JSON.stringify({ status:'PASS', source:'synthetic input / actual VRM renderer', results }, null, 2));
    } finally { clearInterval(timer); }
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode=1; });
