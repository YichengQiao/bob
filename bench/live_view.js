// Drives the live preview page in Chromium for bench/test_live.py:
//   node live_view.js URL SCRIPT SKIN.glb [folder for screenshots]
const {chromium} = require('playwright'), fs = require('fs'), assert = require('assert');
const [url, script, skin, shots] = process.argv.slice(2);
(async () => {
  const browser = await chromium.launch({args: ['--use-gl=angle', '--use-angle=swiftshader', '--enable-unsafe-swiftshader', '--ignore-gpu-blocklist']});
  const page = await browser.newPage({viewport: {width: 800, height: 560}}), bad = [];
  page.on('pageerror', e => bad.push(e.message));
  page.on('console', m => { if (/error|INVALID|refused/i.test(m.text()) || m.type() === 'error') bad.push(m.text()); });
  const shot = n => shots ? page.screenshot({path: shots + '/' + n + '.png'}) : 0;
  const rev = n => page.waitForFunction(n => bobLive.rev >= n && bobLive.frames > 0, n, {timeout: 20000});
  const text = id => page.evaluate(id => document.getElementById(id).textContent, id), cam = () => page.evaluate(() => JSON.stringify(bobLive.cam));
  const near = (a, b, e = 1e-4) => a.forEach((x, i) => assert(Math.abs(x - b[i]) < e, a + ' is not ' + b));
  const src = fs.readFileSync(script, 'utf8');
  await page.goto(url); await rev(1);
  // On this triangle x - y stays nonnegative even though its box reaches -1.
  // Also check translated and reflected copies, then a plain node with negative scale.
  const limits = await page.evaluate(() => {
    const p = {pos: new Float32Array([0,0,0, 2,0,0, 2,1,0]), lo: [0,0,0], hi: [2,1,0]};
    const turn = [1,1,0,0, -1,1,0,0, 0,0,1,0, 0,0,0,1];
    const first = {world: turn};
    const a = {world: turn, copies: [ID, trs([4,0,0], [0,0,0,1], [1,1,1]), trs([0,0,1], [0,0,0,1], [-1,1,1])]};
    const b = {world: trs([0,-2,0], [0,0,0,1], [-3,2,1])};
    const s = {batches: [{p, items: [first, a, b]}]};
    bounds(s);
    return [first.lo, first.hi, a.lo, a.hi, b.lo, b.hi, s.lo, s.hi];
  });
  assert.deepEqual(limits, [[0,0,0], [2,3,0], [-3,-2,0], [6,7,1], [-6,-2,0], [0,0,0], [-6,-2,0], [6,7,1]]);
  assert.equal(await page.evaluate(() => scene.lights.length), 1);
  // The script's camera: Bob's (5,-6,4) is (5,4,6) with y up.
  near(await page.evaluate(() => eyeOf(goal)), [5, 4, 6], 1e-3);
  // Drag turns, wheel zooms, and a save keeps that view.
  const before = await cam();
  await page.mouse.move(400, 120); await page.mouse.down(); await page.mouse.move(470, 150, {steps: 3}); await page.mouse.up(); await page.mouse.wheel(0, 120);
  const turned = await cam(); assert.notEqual(before, turned);
  const times = [];
  for (let i = 0; i < 5; i++) {
    const t = Date.now(), r = await page.evaluate(() => bobLive.rev); fs.writeFileSync(script, src.replace('box(1)', `box(${1.1 + i / 10})`));
    await rev(r + 1); times.push(await page.evaluate(() => bobLive.at) - t); await page.waitForTimeout(1200); // let the highlight end
  }
  console.log('save to screen: ' + times.sort((a, b) => a - b).join(', ') + ' ms');
  assert.equal(await cam(), turned, 'the view stays on a save');
  assert.deepEqual(await page.evaluate(() => bobLive.fresh), ['box1'], 'only the changed part lights up');
  // Fly turns about the eye, including on the first frame, and travels along the new line of sight.
  const eye = () => page.evaluate(() => eyeOf(cam));
  const start = await eye(), yaw = await page.evaluate(() => cam.yaw);
  await page.click('#fly'); await page.keyboard.press('ArrowRight');
  await page.waitForFunction(y => cam.yaw < y && cam.yaw === goal.yaw, yaw);
  near(await eye(), start);
  const dir = await page.evaluate(() => dirOf(goal)), dist = await page.evaluate(() => goal.dist);
  await page.keyboard.down('w');
  await page.waitForFunction(p => len(sub(eyeOf(cam), p)) > .01, start);
  // Opposing keys let the viewer go idle. Releasing S must restart flight without another W keydown.
  await page.keyboard.down('s');
  await page.waitForFunction(() => !need);
  const paused = await eye();
  await page.keyboard.up('s');
  await page.waitForFunction(p => len(sub(eyeOf(cam), p)) > .01, paused, {timeout: 3000});
  await page.keyboard.up('w');
  near(await page.evaluate(p => norm(sub(p, eyeOf(goal))), start), dir);
  assert.equal(await page.evaluate(() => goal.dist), dist);
  assert.equal(await page.evaluate(() => wire), false);
  await page.keyboard.down('d'); await page.evaluate(() => window.dispatchEvent(new Event('blur')));
  assert.equal(await page.evaluate(() => held.size), 0); await page.keyboard.up('d');
  const stopped = await cam();
  // An error lies over the last good model.
  fs.writeFileSync(script, src + 'x = boxx(1)\n'); await page.waitForSelector('#error:not([hidden])');
  assert.match(await text('msg'), /did you mean 'box'/); assert.equal(await page.evaluate(() => scene.parts.length), 2); await shot('error');
  fs.writeFileSync(script, src); await page.waitForSelector('#error', {state: 'hidden'});
  assert.equal(await cam(), stopped, 'fly view survives a bad save and recovery');
  assert.equal(await page.getAttribute('#fly', 'aria-pressed'), 'true');
  await page.keyboard.press('Escape'); assert.equal(await cam(), stopped);
  await page.keyboard.press('w'); assert.equal(await page.evaluate(() => wire), true); await page.keyboard.press('w');
  await page.keyboard.press('v'); await page.keyboard.press('c');
  assert.equal(await page.getAttribute('#fly', 'aria-pressed'), 'false');
  // Parts: hide one, and it stays hidden after a save.
  await page.click('#bparts'); await page.click('[aria-label="Hide ball"]'); const r = await page.evaluate(() => bobLive.rev);
  fs.writeFileSync(script, src + 'c = cyl(0.2, 1, at=(0, 2, 0))\n'); await rev(r + 1);
  assert.deepEqual(await page.evaluate(() => scene.parts.map(n => [n.name, n.show])), [['box1', true], ['ball', false], ['c', true]]);
  assert.deepEqual(await page.evaluate(() => bobLive.fresh), ['c']); await page.click('#all'); await page.click('#xparts');
  // Double click focuses on the part under it.
  await page.click('#camera'); await page.waitForTimeout(300);
  const at = await page.evaluate(() => { snap(); const n = scene.parts[1], c = mulv(add(n.lo, n.hi), .5), e = eyeOf(cam), f = mulv(dirOf(cam), -1), r = [Math.cos(cam.yaw), 0, -Math.sin(cam.yaw)], u = cross(r, f), d = sub(c, e), t = halfTan(cam, aspect()) * dot(d, f);
    return [(dot(d, r) / t / aspect() + 1) / 2 * canvas.clientWidth, (1 - dot(d, u) / t) / 2 * canvas.clientHeight]; });
  await page.mouse.dblclick(...at); near(await page.evaluate(() => goal.at), [2, 0, 0], .02);
  // Path traced picture beside the model.
  await page.waitForFunction(() => cam.dist === goal.dist);
  await page.keyboard.press('v'); await page.keyboard.press('ArrowLeft');
  const request = page.waitForRequest(r => r.method() === 'POST' && r.url().includes('/render'));
  await page.click('#render');
  const view = (await request).postDataJSON().view, [x, y, z] = await eye();
  near(view.at, [x, -z, y]);
  near(view.look, await page.evaluate(() => [goal.at[0], -goal.at[2], goal.at[1]]));
  await page.keyboard.press('Escape');
  await page.waitForFunction(() => /^Path traced/.test(document.getElementById('note').textContent), null, {timeout: 60000});
  await page.waitForFunction(() => document.querySelector('#pic img').naturalWidth > 0); await shot('render');
  async function renderView(button, width, height) {
    await page.setViewportSize({width, height});
    const request = page.waitForRequest(r => r.method() === 'POST' && new URL(r.url()).pathname === '/render');
    await page.click(button);
    const body = (await request).postDataJSON();
    assert(body.view);
    near([body.aspect], [width / height]);
    near([body.view.fov], await page.evaluate(a => [2 * Math.atan(halfTan(goal, a)) * 180 / Math.PI], width / height));
  }
  // Check the request after resizing with the comparison pane open, without tracing more pictures.
  await page.route('**/render', route => route.fulfill({status: 204}));
  await renderView('#again', 720, 960);
  await renderView('#fine', 901, 600);
  await page.unroute('**/render'); await page.click('#xshot');
  await page.setViewportSize({width: 800, height: 560});
  // Skins, node animation and instancing.
  const b64 = fs.readFileSync(skin).toString('base64');
  await page.evaluate(b => { state.hints = {}; moved = false; show(Uint8Array.from(atob(b), c => c.charCodeAt(0)).buffer, 999); play(false); }, b64);
  const pose = t => page.evaluate(t => { animate(scene, 0, t); clock = t; scene.dirty = true; showTime(); draw(); const b = scene.batches.find(b => b.skin), q = skinned(scene, b); return {top: at3(q, 64), foot: at3(q, 0), slide: scene.nodes[3].world.slice(12, 15)}; }, t);
  let p = await pose(0); near(p.top, [.2, 2, 0]); near(p.slide, [-1, 0, 0]);
  p = await pose(1); near(p.top, [1, .8, 0]); near(p.foot, [.2, 0, 0]); near(p.slide, [0, 0, 0]);
  await page.evaluate(() => { fit([-1.5, 0, -1], [1.5, 2.2, 2]); snap(); }); await pose(.5); await page.waitForTimeout(200); await shot('skin');
  assert.equal(await page.evaluate(() => scene.batches.find(b => !b.skin).n), 4, 'one box and three instances in one draw');
  const click = await page.evaluate(() => { const s = document.getElementById('scrub'); s.value = .5; s.dispatchEvent(new Event('input')); return [clock, playing]; });
  assert.deepEqual(click, [1, false]); await page.click('#play'); await page.waitForTimeout(250); assert(await page.evaluate(() => clock !== 1 && playing)); await page.click('#play');
  const e = await page.evaluate(() => gl.getError()); assert.equal(e, 0); assert.deepEqual(bad, []);
  await browser.close();
})().catch(e => { console.error(e); process.exit(1); });
