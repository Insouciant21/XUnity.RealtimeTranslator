import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright-core';

const here = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(here, '../../../..');
const sessionPath = path.join(root, 'AutoTranslator', '.realtime-translator-configurator-session.json');
const artifacts = path.join(root, '.codex-ui-check');
const edge = 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const session = JSON.parse(fs.readFileSync(sessionPath, 'utf8'));
const url = `http://127.0.0.1:${session.port}/?token=${encodeURIComponent(session.token)}`;

fs.mkdirSync(artifacts, { recursive: true });
const browser = await chromium.launch({ executablePath: edge, headless: true });

try {
  for (const target of [
    { name: 'react-desktop', viewport: { width: 1440, height: 900 } },
    { name: 'react-mobile', viewport: { width: 390, height: 844 } },
  ]) {
    const context = await browser.newContext({ viewport: target.viewport, deviceScaleFactor: 1 });
    const page = await context.newPage();
    const errors = [];
    page.on('console', message => {
      if (message.type() === 'error') errors.push(message.text());
    });
    page.on('pageerror', error => errors.push(error.message));

    await page.goto(url, { waitUntil: 'networkidle' });
    await page.getByText('Translator DLL 已部署', { exact: true }).waitFor();
    assert.equal(await page.getByRole('heading', { name: '运行概览' }).count(), 1);
    assert.equal(await page.getByRole('spinbutton', { name: '最大并发' }).getAttribute('max'), '1024');
    assert.equal(await page.getByRole('spinbutton', { name: '失败重试次数' }).inputValue(), '10');
    assert.equal(await page.getByRole('spinbutton', { name: '连续错误上限' }).inputValue(), '1024');
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), true);
    await page.locator('.settings-list').scrollIntoViewIfNeeded();
    await page.screenshot({ path: path.join(artifacts, `${target.name}-retry-limits.png`) });

    if (target.name === 'react-mobile') {
      const saveBox = await page.getByRole('button', { name: '保存配置' }).boundingBox();
      assert.ok(saveBox && saveBox.x >= 0 && saveBox.x + saveBox.width <= target.viewport.width);
      assert.equal(await page.locator('.sidebar .nav-item').count(), 4);
    }

    await page.getByRole('button', { name: '模型接口' }).click();
    const qwenProvider = page.getByRole('radio', { name: 'Qwen-MT' });
    const compatibleProvider = page.getByRole('radio', { name: 'OpenAI-compatible' });
    assert.notEqual(await qwenProvider.getAttribute('aria-checked'), await compatibleProvider.getAttribute('aria-checked'));
    await compatibleProvider.click();
    assert.equal(await compatibleProvider.getAttribute('aria-checked'), 'true');
    assert.ok((await page.getByRole('textbox', { name: 'OpenAI-compatible 实时翻译模型' }).inputValue()).trim().length > 0);
    assert.equal(await page.locator('.form-panel').first().getByRole('checkbox', { name: 'JSON response_format' }).isChecked(), true);
    await page.locator('.provider-selector').scrollIntoViewIfNeeded();
    await page.screenshot({ path: path.join(artifacts, `${target.name}-provider.png`) });
    const terminologyHeading = page.getByRole('heading', { name: '术语提取接口' });
    await terminologyHeading.waitFor();
    assert.ok((await page.getByRole('textbox', { name: 'OpenAI-compatible 术语提取模型' }).inputValue()).trim().length > 0);
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), true);
    await terminologyHeading.scrollIntoViewIfNeeded();
    await page.screenshot({ path: path.join(artifacts, `${target.name}-models.png`) });

    await page.getByRole('button', { name: '术语工作台' }).click();
    const firstSource = page.locator('.term-table input[type="text"]').first();
    await firstSource.waitFor();
    assert.ok((await firstSource.inputValue()).trim().length > 0);
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), true);
    assert.equal(await page.getByRole('button', { name: 'AI 提取术语' }).count(), 1);
    assert.equal(await page.getByRole('button', { name: '对齐翻译缓存' }).count(), 1);
    const categoryFilter = page.getByRole('combobox', { name: '按类型筛选术语' });
    const rowCategories = page.locator('.term-table tbody tr select');
    assert.equal(await categoryFilter.inputValue(), 'all');
    const firstCategory = await rowCategories.first().inputValue();
    await categoryFilter.selectOption(firstCategory);
    assert.ok(await rowCategories.count() > 0);
    assert.equal(await rowCategories.evaluateAll((elements, category) => elements.every(element => element.value === category), firstCategory), true);
    await categoryFilter.scrollIntoViewIfNeeded();
    await page.screenshot({ path: path.join(artifacts, `${target.name}-glossary-filter.png`) });
    await categoryFilter.selectOption('all');
    await page.route('**/api/terminology/extract', route => {
      const request = route.request().postDataJSON();
      assert.equal(request.sourceMode, 'upload');
      assert.equal(request.uploadedFileName, 'ui-source.txt');
      assert.equal(request.uploadedText, '【騎士レオン】が城門を離れた');
      assert.equal(request.localFilePath, '');
      assert.equal(request.candidateLimit, 0);
      assert.equal(request.categories.length, 8);
      assert.equal(request.languagePolicy, 'auto');
      assert.equal(request.useJsonMode, true);
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ id: 'ui-extract', kind: 'terminology-extraction', status: 'queued' }),
      });
    });
    await page.route('**/api/terminology/jobs/ui-extract', route => route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        id: 'ui-extract', kind: 'terminology-extraction', status: 'completed', progress: 1, total: 1,
        message: 'AI 已生成 1 个术语', autoApplied: 0,
        result: [{ source: '騎士レオン', target: '骑士雷昂', category: 'character', confidence: 0.95, reason: '方括号内角色名' }],
      }),
    }));
    await page.getByRole('button', { name: 'AI 提取术语' }).click();
    await page.getByRole('heading', { name: 'LLM 自动抽取术语' }).waitFor();
    assert.equal(await page.locator('.extract-dialog input[type="number"]').count(), 4);
    assert.equal(await page.locator('.category-picker input[type="checkbox"]').count(), 8);
    assert.equal(await page.getByRole('combobox', { name: '术语源语言策略' }).inputValue(), 'auto');
    assert.equal(await page.getByRole('button', { name: '上传 TXT' }).getAttribute('aria-pressed'), 'true');
    await page.getByRole('button', { name: '本地路径' }).click();
    assert.equal(await page.getByRole('textbox', { name: '本地 TXT 路径' }).count(), 1);
    await page.getByRole('button', { name: '上传 TXT' }).click();
    await page.locator('.extract-dialog input[type="file"]').setInputFiles({
      name: 'ui-source.txt',
      mimeType: 'text/plain',
      buffer: Buffer.from('【騎士レオン】が城門を離れた'),
    });
    await page.getByText('ui-source.txt ·', { exact: false }).waitFor();
    await page.screenshot({ path: path.join(artifacts, `${target.name}-extract.png`) });
    await page.locator('.extract-dialog').getByRole('button', { name: '开始抽取' }).click();
    await page.locator('.extract-dialog').getByText('騎士レオン', { exact: true }).waitFor();
    await page.screenshot({ path: path.join(artifacts, `${target.name}-extract-results.png`) });
    await page.locator('.extract-dialog').getByRole('button', { name: '关闭' }).first().click();
    await page.route('**/api/translation/alignment', route => route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ id: 'ui-alignment', kind: 'translation-alignment', status: 'queued' }),
    }));
    await page.route('**/api/jobs/ui-alignment', route => route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        id: 'ui-alignment', kind: 'translation-alignment', status: 'completed', progress: 1, total: 1,
        message: 'LLM 已生成 1 条缓存修订', meta: { candidateTotal: 1217, candidateProcessed: 120, backup: 'D:\\backup\\pre-alignment.txt' },
        result: [{
          lineNumber: 98,
          source: '星見亭の依頼で、アリサは月影の森へ向かった。',
          currentTranslation: '受观星亭委托，爱丽莎前往月影森林。',
          translation: '受观星亭委托，艾丽莎前往月影森林。',
          requiredTerms: [{ source: 'アリサ', target: '艾丽莎' }, { source: '星見亭', target: '观星亭' }],
          confidence: 0.96,
        }],
      }),
    }));
    await page.getByRole('button', { name: '对齐翻译缓存' }).click();
    await page.getByRole('heading', { name: 'LLM 对齐翻译缓存' }).waitFor();
    assert.equal(await page.locator('.alignment-dialog input[type="number"]').count(), 3);
    assert.equal(await page.getByText('不会修改术语库', { exact: true }).count(), 1);
    await page.screenshot({ path: path.join(artifacts, `${target.name}-alignment.png`) });
    await page.locator('.alignment-dialog').getByRole('button', { name: '开始对齐' }).click();
    await page.locator('.alignment-dialog').getByText('LLM 修订', { exact: true }).waitFor();
    assert.equal(await page.getByText('分析前已备份', { exact: false }).count(), 1);
    assert.equal(await page.locator('.alignment-dialog textarea').inputValue(), '受观星亭委托，艾丽莎前往月影森林。');
    await page.screenshot({ path: path.join(artifacts, `${target.name}-alignment-results.png`) });
    await page.locator('.alignment-dialog').getByRole('button', { name: '关闭' }).first().click();
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), true);
    await page.getByRole('button', { name: '运行概览' }).click();

    await page.screenshot({ path: path.join(artifacts, `${target.name}.png`) });
    assert.deepEqual(errors, []);
    await context.close();
  }
  console.log('ui-check: desktop and mobile passed');
} finally {
  await browser.close();
}
