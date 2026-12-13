import React, {useEffect, useState} from 'react';
import './Intelligence.css';

const defaultAPI = process.env.NODE_ENV === 'development' ? 'http://127.0.0.1:8000' : '';
const API = (process.env.REACT_APP_INTELLIGENCE_API || defaultAPI).replace(/\/$/, '');
const PATH = `${API}/api/intelligence`;
const deliveryLabels = {pending: '等待自动重试', sending: '正在发送', sent: '已发送', failed: '发送失败'};
const emptyFilter = {publisher: '', query: ''};
const newsFeatures = [
  ['enabled', '新闻入库'],
  ['mcp_enabled', 'MCP 查询'],
  ['ai_enabled', 'AI 摘要'],
  ['wechat_enabled', '企业微信推送'],
];

async function request(path, options) {
  const response = await fetch(`${PATH}${path}`, options);
  if (!response.ok) throw new Error(String(response.status));
  return response.json();
}

function ProviderAccess({providers}) {
  if (!providers.length) return null;
  return <section className="intel-access" aria-label="来源与权限" tabIndex={0}>
    <table>
      <thead><tr>
        <th scope="col">出版商</th>
        <th scope="col">个人 RSS 计数</th>
        {newsFeatures.map(([key, label]) => <th key={key} scope="col">{label}</th>)}
      </tr></thead>
      <tbody>{providers.map(source => <tr key={source.key}>
        <th scope="row"><span className={source.enabled ? 'provider ready' : 'provider'}>
          {source.publisher} · {source.enabled ? '自动采集' : source.reader_refresh ? '个人订阅' : '仅配置 RSS'}
        </span></th>
        <td>{source.reader_refresh ? <>
          {source.item_count == null ? '暂无计数' : `${source.item_count} 条`}
          <small>{source.last_checked_at ? <time dateTime={source.last_checked_at}>
            上次检查 {new Date(source.last_checked_at).toLocaleString('zh-CN')}
          </time> : '尚未检查'}</small>
        </> : '未启用'}</td>
        {newsFeatures.map(([key]) => {
          const available = source.enabled && source[key];
          return <td key={key} className={available ? 'available' : ''}>{available ? '已启用' : '未启用'}</td>;
        })}
      </tr>)}</tbody>
    </table>
  </section>;
}

export default function Intelligence({navigation}) {
  const [items, setItems] = useState([]);
  const [status, setStatus] = useState(null);
  const [query, setQuery] = useState('');
  const [filter, setFilter] = useState(emptyFilter);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const [token, setToken] = useState('');
  const [delivery, setDelivery] = useState(null);
  const [wechatError, setWechatError] = useState('');
  const [sending, setSending] = useState(false);

  useEffect(() => {
    const title = document.title;
    const lang = document.documentElement.lang;
    document.title = 'Freedium Intelligence · 市场新闻';
    document.documentElement.lang = 'zh-CN';
    return () => {
      document.title = title;
      document.documentElement.lang = lang;
    };
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    let active = true;
    const timeout = setTimeout(() => controller.abort(), 15000);
    const params = new URLSearchParams({limit: '100'});
    if (filter.publisher) params.set('publisher', filter.publisher);
    if (filter.query) params.set('q', filter.query);
    const options = {signal: controller.signal};
    setLoading(true);
    setError('');
    Promise.all([request(`/news?${params}`, options), request('/status', options)])
      .then(([news, monitor]) => {
        if (!active) return;
        // The API may have switched modes between these two requests.
        const expected = monitor.demo_mode ? 'simulated' : 'metadata_only';
        if (typeof monitor.demo_mode !== 'boolean' || !Array.isArray(monitor.providers) ||
            !Array.isArray(news.items) || !news.items.every(item => item.entitlement === expected)) {
          throw new Error('Invalid news response');
        }
        setItems(news.items);
        setStatus(monitor);
      })
      .catch(() => {
        if (active) {
          setItems([]);
          setStatus(null);
          setError(controller.signal.aborted ? '读取新闻超时。' : '无法读取新闻或确认数据来源。');
          controller.abort(); // Cancel the other request if only one failed.
        }
      })
      .finally(() => {
        clearTimeout(timeout);
        if (active) setLoading(false);
      });
    return () => {
      active = false;
      clearTimeout(timeout);
      controller.abort();
    };
  }, [filter]);

  const deliveryId = delivery?.id;
  const deliveryState = delivery?.state;
  const wechatConfigured = status?.wechat_configured;
  useEffect(() => {
    if (!wechatConfigured || !deliveryId || !token || !['pending', 'sending'].includes(deliveryState)) return;
    const controller = new AbortController();
    const timer = setInterval(async () => {
      try {
        const current = await request(`/wechat/${deliveryId}`, {
          headers: {Authorization: `Bearer ${token}`},
          signal: controller.signal,
        });
        if (!controller.signal.aborted) {
          setDelivery(current);
          setWechatError('');
        }
      } catch {
        if (!controller.signal.aborted) setWechatError('暂时无法读取推送状态。');
      }
    }, 2000);
    return () => {
      controller.abort();
      clearInterval(timer);
    };
  }, [deliveryId, deliveryState, token, wechatConfigured]);

  async function sendTest(retry) {
    setSending(true);
    setWechatError('');
    try {
      setDelivery(await request(retry ? `/wechat/${deliveryId}/retry` : '/wechat/test', {
        method: 'POST',
        headers: {Authorization: `Bearer ${token}`},
      }));
    } catch (err) {
      setWechatError(err.message === '401' ? '管理令牌无效。' : '无法提交微信推送，请检查后台配置或推送状态。');
    } finally {
      setSending(false);
    }
  }

  const awaitingRetry = ['pending', 'sending'].includes(deliveryState);
  const enabledCount = status?.providers.filter(source => source.enabled).length;
  const canIngest = status?.providers.some(source =>
    source.enabled && (!filter.publisher || filter.publisher === source.publisher));

  return <main className="intel-page">
    <header className="intel-header">
      <div>
        <div className="intel-kicker">FREEDIUM / INTELLIGENCE</div>
        <h1>Market Intelligence<span>.</span></h1>
        <p>{!status ? '数据来源待确认' : status.demo_mode
          ? '模拟模式 · 所有新闻均为虚构测试情景'
          : '个人 RSS 订阅仅更新条目数。新闻入库及后续使用需按来源授权。'}</p>
      </div>
      {navigation}
    </header>
    <section className="intel-stats">
      <div><strong>{status?.providers.length ?? '—'}</strong><span>出版商</span></div>
      <div><strong>{loading || error ? '—' : items.length}</strong><span>当前结果</span></div>
      <div><strong>{status?.providers.filter(source => source.configured ?? source.enabled).length ?? '—'}</strong>
        <span>已配置 Feed · {status?.demo_mode ? '自动采集' : '新闻入库'} {enabledCount ?? '—'}</span></div>
    </section>
    <form className="intel-toolbar" onSubmit={event => {
      event.preventDefault();
      setFilter({...filter, query: query.trim()});
    }}>
      <input aria-label="新闻关键词" value={query} onChange={event => setQuery(event.target.value)} placeholder="搜索新闻关键词..." />
      <select aria-label="出版商" value={filter.publisher} onChange={event => setFilter({
        publisher: event.target.value, query: query.trim(),
      })}>
        <option value="">全部出版商</option>
        {!status && filter.publisher && <option>{filter.publisher}</option>}
        {status?.providers.map(source => <option key={source.key}>{source.publisher}</option>)}
      </select>
      <button type="submit">搜索 / 刷新</button>
      {(query || filter.query || filter.publisher) && <button type="button" className="intel-reset" onClick={() => {
        setQuery('');
        setFilter(emptyFilter);
      }}>清空筛选</button>}
    </form>
    {status && (status.demo_mode ? <section className="provider-strip">
      {status.providers.map(source => <span key={source.key} className={source.enabled ? 'provider ready' : 'provider'}>
        {source.publisher} · {source.enabled ? '自动采集' : source.configured ? 'RSS 仅手动' : '待授权或配置'}
      </span>)}
    </section> : <ProviderAccess providers={status.providers} />)}
    {wechatConfigured && <section aria-label="微信推送测试">
      <div className="intel-toolbar">
        <input type="password" aria-label="管理令牌" placeholder="管理令牌" autoComplete="off" value={token} onChange={event => setToken(event.target.value)} />
        <button disabled={!token || sending || awaitingRetry} onClick={() => sendTest(false)}>发送微信测试</button>
        {deliveryState === 'failed' && <button disabled={!token || sending} onClick={() => sendTest(true)}>重试失败推送</button>}
      </div>
      {delivery && <p role="status">{deliveryLabels[deliveryState]} · 已尝试 {delivery.attempts} 次{delivery.error && ` · ${delivery.error}`}</p>}
      {wechatError && <p role="alert" className="intel-error">{wechatError}</p>}
    </section>}
    {error ? <div className="intel-error" role="alert">
      {error} <button type="button" onClick={() => setFilter({...filter})}>重试查询</button>
    </div> :
      loading ? <div className="intel-empty" role="status">正在读取新闻...</div> :
      items.length ? <section className="intel-list">
        {items.map(item => <article className="intel-card" key={item.id}>
          <div className="intel-card-top">
            <span>{item.publisher} · {item.entitlement === 'simulated' ? '模拟数据' : 'Feed 元数据'}</span>
            <span className={`priority ${item.alert_level}`}>{item.alert_level}</span>
          </div>
          <h2>{item.title_zh || item.title}</h2>
          <p>{item.summary_zh || item.title}</p>
          <div className="intel-card-bottom">
            <span>{new Date(item.published_at).toLocaleString()}</span>
            {item.entitlement === 'metadata_only' && /^https?:\/\//i.test(item.url) &&
              <a href={item.url} target="_blank" rel="noreferrer">查看原文 ↗</a>}
          </div>
        </article>)}
      </section> : <div className="intel-empty">
        {status && !status.demo_mode && !canIngest
          ? `${filter.publisher ? '所选来源' : '当前所有来源均'}未启用新闻入库。请先取得相应授权，再配置允许入库的来源。`
          : '暂无匹配新闻。'}
      </div>}
  </main>;
}
