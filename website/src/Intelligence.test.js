import React, {act} from 'react';
import {createRoot} from 'react-dom/client';
import App from './App';

const sample = {
  id: 1, publisher: 'Bloomberg', title_zh: '【模拟数据】原油供应紧急事件情景',
  entitlement: 'simulated', published_at: '2026-01-01T00:00:00Z',
  url: 'https://example.invalid/news',
};
const originalFetch = global.fetch;
let root, container;

function serve(items = [sample], demo = true, providers) {
  global.fetch.mockImplementation(async url => ({
    ok: true,
    json: async () => url.endsWith('/status') ? {
      demo_mode: demo,
      providers: providers ?? [{key: 'bloomberg', publisher: 'Bloomberg', configured: true, enabled: !demo,
        mode: demo ? 'simulated' : 'configured_feed'}],
    } : {items},
  }));
}

beforeEach(() => {
  global.IS_REACT_ACT_ENVIRONMENT = true;
  global.fetch = jest.fn();
  window.history.replaceState({}, '', '/?view=intelligence');
  container = document.createElement('div');
  root = createRoot(container);
  serve();
});

afterEach(() => {
  act(() => root.unmount());
  global.fetch = originalFetch;
  delete global.IS_REACT_ACT_ENVIRONMENT;
  jest.useRealTimers();
  window.history.replaceState({}, '', '/');
});

const renderDashboard = () => act(async () => root.render(<App />));
const find = selector => container.querySelector(selector);
const article = () => find('article');
const button = name => [...container.querySelectorAll('button')].find(el => el.textContent === name);
const reader = {
  key: 'bloomberg', publisher: 'Bloomberg', configured: true, enabled: false,
  reader_refresh: true, last_checked_at: '2026-01-01T12:00:00Z', item_count: 0,
};

test('Intelligence skips Reader effects and never links a simulated story', async () => {
  await renderDashboard();
  expect(document.title).toContain('Freedium Intelligence');
  expect(document.documentElement.lang).toBe('zh-CN');
  expect(global.fetch).toHaveBeenCalledTimes(2);
  expect(global.fetch.mock.calls.every(([url]) => url.includes('/api/intelligence/'))).toBe(true);
  expect(article().textContent).toContain('Bloomberg · 模拟数据');
  expect(find('.provider').textContent).toBe('Bloomberg · RSS 仅手动');
  expect(find('.intel-stats div:last-child strong').textContent).toBe('1');
  expect(find('.intel-stats').textContent).toContain('自动采集 0');
  expect(find('article a')).toBeNull();
});

test('Feed metadata links to the publisher and hides non-HTTP links', async () => {
  const metadata = {id: 2, publisher: 'Bloomberg', title: 'A headline', entitlement: 'metadata_only',
    url: sample.url, published_at: sample.published_at};
  serve([metadata, {...metadata, id: 3, url: 'file:///example'}], false);
  await renderDashboard();
  expect(article().textContent).toContain('Bloomberg · Feed 元数据');
  expect(find('.provider').textContent).toBe('Bloomberg · 自动采集');
  expect(container.querySelectorAll('article a')).toHaveLength(1);
  expect(find('article a').href).toBe(metadata.url);
});

test('personal RSS counts stay separate from news access even with conflicting flags', async () => {
  serve([], false, [{...reader, mcp_enabled: true, ai_enabled: true, wechat_enabled: true}]);
  await renderDashboard();
  expect(find('.provider').textContent).toBe('Bloomberg · 个人订阅');
  expect(find('tbody td').textContent).toContain('0 条');
  expect(find('time').dateTime).toBe(reader.last_checked_at);
  expect(container.querySelectorAll('tbody .available')).toHaveLength(0);
  expect(find('.intel-empty').textContent).toContain('未启用新闻入库');
  expect(find('.intel-empty').textContent).toContain('授权');
  expect(article()).toBeNull();
});

test('mixed sources expose independent permissions and explain reader-only selections', async () => {
  serve([], false, [
    {...reader, item_count: null, last_checked_at: null},
    {key: 'reuters', publisher: 'Reuters', configured: true, enabled: true, reader_refresh: false,
      mcp_enabled: true, ai_enabled: false, wechat_enabled: true},
  ]);
  await renderDashboard();
  expect(find('tbody td').textContent).toBe('暂无计数尚未检查');
  expect(find('time')).toBeNull();
  expect([...container.querySelectorAll('thead th')].map(cell => cell.textContent)).toEqual([
    '出版商', '个人 RSS 计数', '新闻入库', 'MCP 查询', 'AI 摘要', '企业微信推送',
  ]);
  expect([...container.querySelectorAll('tbody tr:last-child td')].map(cell => cell.textContent)).toEqual([
    '未启用', '已启用', '已启用', '未启用', '已启用',
  ]);
  expect(find('.intel-empty').textContent).toBe('暂无匹配新闻。');
  await act(async () => {
    find('select').value = 'Bloomberg';
    find('select').dispatchEvent(new Event('change', {bubbles: true}));
  });
  expect(find('.intel-empty').textContent).toContain('所选来源未启用新闻入库');
});

test('an empty live configuration never fills in simulated publishers', async () => {
  serve([], false, []);
  await renderDashboard();
  expect(find('select').options).toHaveLength(1);
  expect(find('.provider')).toBeNull();
  expect(find('.intel-empty').textContent).toContain('未启用新闻入库');
  expect(article()).toBeNull();
});

test('a mode change between responses hides conflicting data until retry', async () => {
  serve([sample], false);
  await renderDashboard();
  expect(article()).toBeNull();
  expect(find('[role=alert]').textContent).toContain('确认数据来源');
  serve();
  await act(async () => button('重试查询').click());
  expect(article().textContent).toContain(sample.title_zh);
});

test('publisher changes apply the typed query and a retry retains both filters', async () => {
  await renderDashboard();
  const input = find('input');
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(input, ' 原油 ');
    input.dispatchEvent(new Event('input', {bubbles: true}));
  });
  global.fetch.mockResolvedValueOnce({ok: false, status: 503});
  await act(async () => {
    find('select').value = 'Bloomberg';
    find('select').dispatchEvent(new Event('change', {bubbles: true}));
  });
  expect(find('select').value).toBe('Bloomberg');
  expect(article()).toBeNull();
  expect(global.fetch.mock.calls[3][1].signal.aborted).toBe(true);
  await act(async () => button('重试查询').click());
  const news = () => global.fetch.mock.calls.map(([url]) => url).filter(url => url.includes('/news?'));
  expect(news()[1]).toBe(news()[2]);
  const params = new URL(news()[2], window.location.origin).searchParams;
  expect(params.get('q')).toBe('原油');
  expect(params.get('publisher')).toBe('Bloomberg');
  expect(article().textContent).toContain(sample.title_zh);
  await act(async () => button('清空筛选').click());
  expect(news()[3]).toBe(news()[0]);
  expect(input.value).toBe('');
});

test('a stalled request times out and a retry can recover', async () => {
  jest.useFakeTimers();
  global.fetch.mockImplementationOnce((url, {signal}) => new Promise((resolve, reject) => {
    signal.addEventListener('abort', () => reject(new Error('aborted')));
  }));
  await renderDashboard();
  await act(async () => jest.advanceTimersByTime(15000));
  expect(find('[role=alert]').textContent).toContain('超时');
  await act(async () => button('重试查询').click());
  expect(article().textContent).toContain(sample.title_zh);
});
