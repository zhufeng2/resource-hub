// Run with Node.js and Playwright; BROWSER=webkit selects WebKit.
// Set CHROME_CHANNEL=chrome to use an installed Chrome instead of bundled Chromium.
// Viewport resizing checks layout/focus; a real phone is still needed to check its OS keyboard.
const { chromium, webkit } = require('playwright');
const { readFile } = require('node:fs/promises');
const path = require('node:path');
const assert = require('node:assert/strict');

async function loginApi(route, pathname) {
  if (pathname === '/api/login') {
    const data = route.request().postDataJSON();
    assert.ok(['keyboard-test', 'test@example.com'].includes(data.username));
    assert.equal(data.password, '023456');
    return route.fulfill({ json: { username: 'keyboard-test', csrf: 'signed-in', preferences: {} } });
  }
  if (pathname === '/api/history') return route.fulfill({ json: { items: [] } });
  if (pathname === '/api/password/reset') {
    assert.deepEqual(route.request().postDataJSON(), {
      email: 'test@example.com', code: '123456', password: '023456'
    });
    return route.fulfill({ json: { ok: true, username: 'keyboard-test', message: '密码已重置，请使用新密码登录。' } });
  }
  return route.fulfill({ json: { csrf: 'test-csrf', preferences: {}, password_reset_enabled: true } });
}

async function serve(page, respond = loginApi) {
  await page.route('http://login.test/**', async route => {
    const url = new URL(route.request().url());
    if (url.pathname.startsWith('/api/')) return respond(route, url.pathname);
    const file = url.pathname === '/' || url.pathname === '/profile' ? 'index.html' : url.pathname.replace('/assets/', '');
    const contentType = file.endsWith('.js') ? 'text/javascript' : file.endsWith('.css') ? 'text/css' : 'text/html';
    await route.fulfill({ body: await readFile(path.join(__dirname, '../static', file)), contentType });
  });
}

(async () => {
  for (const engine of [process.env.BROWSER === 'webkit' ? webkit : chromium]) {
    const browser = await engine.launch({ headless: true,
      ...(engine === chromium && process.env.CHROME_CHANNEL ? { channel: process.env.CHROME_CHANNEL } : {}) });
    try {
      for (const width of [320, 390, 768]) {
        const context = await browser.newContext({ viewport: { width, height: 844 }, isMobile: true, hasTouch: true });
        const page = await context.newPage();
        await serve(page);
        await page.goto('http://login.test/');
        await page.locator('#login-trigger').click();
        // Phones use an in-flow page section, not a top-layer fixed dialog.
        assert.equal(await page.locator('#login-panel').isVisible(), true, `${engine.name()} ${width}: panel visible`);
        assert.equal(await page.locator('dialog[open]').count(), 0, `${engine.name()} ${width}: no open dialog`);
        assert.equal(await page.locator('#login-panel').evaluate(el => getComputedStyle(el).position), 'static',
          `${engine.name()} ${width}: panel is in normal flow`);
        assert.equal(await page.locator('#login-panel').evaluate(el => {
          for (let node = el; node; node = node.parentElement) if (getComputedStyle(node).position === 'fixed') return true;
          return false;
        }), false, `${engine.name()} ${width}: panel must not sit in a fixed layer`);
        const username = page.locator('#login-panel [name=username]');
        const password = page.locator('#login-panel [name=password]');
        assert.equal(await username.evaluate(el => !!el.closest('label')), false,
          `${engine.name()} ${width}: login input must not be wrapped in a label`);
        assert.equal(await username.evaluate(el => el.labels?.[0]?.textContent), '用户名或绑定邮箱');
        await username.tap();
        await username.pressSequentially('keyboard-test');
        for (const height of [520, 380, 844]) {
          await page.setViewportSize({ width, height });
          assert.equal(await username.evaluate(el => el === document.activeElement), true,
            `${engine.name()} ${width}: focus stays in the username field`);
          assert.equal(await username.inputValue(), 'keyboard-test');
        }
        await password.tap();
        await password.pressSequentially('test-password');
        await page.setViewportSize({ width, height: 380 });
        assert.equal(await password.evaluate(el => el === document.activeElement), true,
          `${engine.name()} ${width}: focus stays in the password field`);
        assert.equal(await password.inputValue(), 'test-password');
        await page.setViewportSize({ width, height: 844 });
        await page.locator('#close-login-panel').click();
        assert.equal(await page.locator('#login-panel').isVisible(), false);
        assert.equal(await page.locator('#home-view').isVisible(), true);
        assert.equal(await page.locator('#login-trigger').isVisible(), true);
        await page.locator('#login-trigger').click();
        assert.equal(await password.inputValue(), '');
        await username.tap();
        assert.equal(await username.evaluate(el => el === document.activeElement), true,
          `${engine.name()} ${width}: reopened panel focuses normally`);
        await context.close();
        console.log(`${engine.name()} ${width}px: passed`);
      }
      {
        const context = await browser.newContext({ viewport: { width: 1280, height: 900 } });
        const page = await context.newPage();
        await serve(page);
        await page.goto('http://login.test/');
        const panel = page.locator('#login-panel');
        const username = panel.getByLabel('用户名或绑定邮箱');
        const password = panel.getByLabel('密码', { exact: true });
        await page.locator('#login-trigger').click();
        assert.equal(await panel.isVisible(), true, 'desktop: panel opens');
        assert.equal(await password.evaluate(el => el.closest('dialog') === null), true,
          'desktop: the password field must stay outside the native dialog');
        assert.equal(await page.locator('#home-view').isVisible(), false);
        await panel.getByRole('button', { name: '忘记密码' }).click();
        assert.equal(await panel.getByLabel('新密码', { exact: true }).getAttribute('autocomplete'), 'new-password');
        await panel.getByRole('button', { name: '返回登录' }).click();
        assert.equal(await password.getAttribute('autocomplete'), 'current-password');
        await password.fill('discard-on-close');
        await page.keyboard.press('Escape');
        assert.equal(await panel.isVisible(), false, 'desktop: Escape closes');
        assert.equal(await page.locator('#login-trigger').evaluate(el => el === document.activeElement), true);
        await page.locator('#login-trigger').click();
        assert.equal(await password.inputValue(), '');
        await username.fill('different-account');
        await panel.getByRole('button', { name: '忘记密码' }).click();
        await panel.getByLabel('邮箱', { exact: true }).fill('test@example.com');
        await panel.getByLabel('邮箱验证码', { exact: true }).fill('123456');
        await panel.getByLabel('新密码', { exact: true }).fill('023456');
        await panel.getByLabel('确认新密码', { exact: true }).fill('023456');
        await panel.getByRole('button', { name: '重置密码', exact: true }).click();
        await password.waitFor({ state: 'visible' });
        assert.equal(await username.inputValue(), 'keyboard-test', 'desktop: login uses the recovered username');
        assert.equal(await password.inputValue(), '');
        await username.fill('test@example.com');
        await password.fill('023456');
        await panel.getByRole('button', { name: '登录', exact: true }).click();
        await page.locator('#user-control').waitFor({ state: 'visible' });
        assert.equal(await panel.isVisible(), false, 'desktop: successful login closes the panel');
        await context.close();
        console.log(`${engine.name()} desktop: passed`);
      }
      {
        const page = await browser.newPage();
        const updates = [];
        const bob = { id: 2, username: 'bob', enabled: 1, daily_limit: 17, is_admin: 0 };
        await serve(page, async (route, pathname) => {
          if (pathname === '/api/session') return route.fulfill({ json: {
            id: '1', username: 'admin', csrf: 'test-admin', preferences: {}, is_admin: true, can_manage_users: true
          } });
          if (pathname !== '/api/users') return loginApi(route, pathname);
          if (route.request().method() === 'PATCH') {
            const changes = route.request().postDataJSON();
            updates.push(changes);
            if ('enabled' in changes) bob.enabled = Number(changes.enabled);
            return route.fulfill({ json: { ok: true, enabled: Boolean(bob.enabled) } });
          }
          return route.fulfill({ json: { page: 1, pages: 1, total: 1, items: [bob] } });
        });
        await page.goto('http://login.test/profile?tab=users');
        const users = page.locator('#users-table');
        const dialog = page.locator('#modal');
        await users.getByRole('button', { name: '编辑', exact: true }).click();
        const newPassword = dialog.getByLabel('新密码');
        assert.equal(await newPassword.isEditable(), true);
        await newPassword.evaluate(input => { input.value = '065432'; });
        await dialog.getByLabel('启用账号').uncheck();
        await dialog.getByRole('button', { name: '保存修改' }).click();
        await dialog.waitFor({ state: 'hidden' });
        await users.getByRole('button', { name: '编辑', exact: true }).click();
        await dialog.getByLabel('启用账号').check();
        await newPassword.fill('023456');
        await dialog.getByRole('button', { name: '保存修改' }).click();
        await page.getByText('密码已重置，请使用新密码登录。', { exact: true }).waitFor();
        assert.deepEqual(updates, [{ username: 'bob', enabled: false }, { username: 'bob', enabled: true, password: '023456' }]);
        await page.close();
        console.log(`${engine.name()} shared user edit card: passed`);
      }
      {
        const page = await browser.newPage();
        let expired = false;
        let sessionReads = 0;
        let changes = 0;
        await serve(page, async (route, pathname) => {
          if (pathname === '/api/session') {
            sessionReads += 1;
            return route.fulfill({ json: expired ? { csrf: 'new-anonymous-csrf' }
              : { id: '2', username: 'keyboard-test', preferences: {}, csrf: 'old-signed-in-csrf' } });
          }
          if (pathname === '/api/password') {
            changes += 1;
            expired = true;
            return route.fulfill({ status: 401, json: { error: '请先登录。' } });
          }
          if (pathname === '/api/login') {
            assert.equal(route.request().headers()['x-csrf-token'], 'new-anonymous-csrf');
            if (route.request().postDataJSON().password !== '023456') {
              return route.fulfill({ status: 401, json: { error: '账号或密码错误，或账号已停用。' } });
            }
          }
          return loginApi(route, pathname);
        });
        await page.goto('http://login.test/profile?tab=security');
        const form = page.locator('#password-form');
        await form.getByLabel('当前密码').fill('654321');
        await form.getByLabel('新密码', { exact: true }).fill('023456');
        await form.getByLabel('确认新密码').fill('023456');
        await form.evaluate(element => { element.requestSubmit(); element.requestSubmit(); });
        await page.locator('#login-trigger').click();
        const panel = page.locator('#login-panel');
        await panel.getByLabel('用户名或绑定邮箱').fill('keyboard-test');
        await panel.getByLabel('密码', { exact: true }).fill('wrong-password');
        await panel.getByRole('button', { name: '登录', exact: true }).click();
        await panel.getByText('账号或密码错误，或账号已停用。').waitFor();
        assert.equal(sessionReads, 2, 'failed login does not refresh the anonymous session');
        await panel.getByLabel('密码', { exact: true }).fill('023456');
        await panel.getByRole('button', { name: '登录', exact: true }).click();
        await page.locator('#user-control').waitFor({ state: 'visible' });
        assert.equal(changes, 1, 'password update did not submit twice');
        await page.close();
        console.log(`${engine.name()} session expiry and re-login: passed`);
      }
    } finally { await browser.close(); }
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
