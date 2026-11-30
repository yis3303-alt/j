import React, {useEffect, useState} from 'react';
import './Intelligence.css';

const defaultAPI = process.env.NODE_ENV === 'development' ? 'http://127.0.0.1:8000' : '';
const API = (process.env.REACT_APP_INTELLIGENCE_API || defaultAPI).replace(/\/$/, '');
const PATH = `${API}/api/intelligence`;
const deliveryLabels = {pending: '等待自动重试', sending: '正在发送', sent: '已发送', failed: '发送失败'};

async function request(path, options) {
  const response = await fetch(`${PATH}${path}`, options);
  if (!response.ok) throw new Error(String(response.status));
  return response.json();
}

export default function Intelligence() {
  const [items, setItems] = useState([]);
  const [status, setStatus] = useState(null);
  const [publisher, setPublisher] = useState('');
  const [query, setQuery] = useState('');
  const [filter, setFilter] = useState({query: '', revision: 0});
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const [token, setToken] = useState('');
  const [delivery, setDelivery] = useState(null);
  const [wechatError, setWechatError] = useState('');
  const [sending, setSending] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    const params = new URLSearchParams({limit: '100'});
    if (publisher) params.set('publisher', publisher);
    if (filter.query) params.set('q', filter.query);
    const options = {signal: controller.signal};
    setLoading(true);
    setError('');
    Promise.all([request(`/news?${params}`, options), request('/status', options)])
      .then(([news, monitor]) => {
        if (controller.signal.aborted) return;
        setItems(news.items);
        setStatus(monitor);
      })
      .catch(() => {
        if (!controller.signal.aborted) {
          setItems([]);
          setError('无法读取新闻，请确认 API 已启动后重试。');
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [publisher, filter]);

  const deliveryId = delivery?.id;
  const deliveryState = delivery?.state;
  useEffect(() => {
    if (!deliveryId || !token || !['pending', 'sending'].includes(deliveryState)) return;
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
  }, [deliveryId, deliveryState, token]);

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

  return <main className="intel-page">
    <header className="intel-header">
      <div>
        <div className="intel-kicker">FREEDIUM / INTELLIGENCE</div>
        <h1>Market Intelligence<span>.</span></h1>
        <p>{status?.demo_mode ? '模拟模式 · 所有新闻均为虚构测试情景' : '七家出版商 · 中文新闻摘要 · 市场事件监控'}</p>
      </div>
      <a className="intel-back" href="/">← Reader</a>
    </header>
    <section className="intel-stats">
      <div><strong>{status?.providers.length ?? '—'}</strong><span>出版商</span></div>
      <div><strong>{items.length}</strong><span>当前结果</span></div>
      <div><strong>{status?.providers.filter(source => source.enabled).length ?? '—'}</strong><span>已配置 Feed</span></div>
    </section>
    <form className="intel-toolbar" onSubmit={event => {
      event.preventDefault();
      setFilter(previous => ({query: query.trim(), revision: previous.revision + 1}));
    }}>
      <input aria-label="新闻关键词" value={query} onChange={event => setQuery(event.target.value)} placeholder="搜索新闻关键词..." />
      <select aria-label="出版商" value={publisher} onChange={event => setPublisher(event.target.value)}>
        <option value="">全部出版商</option>
        {status?.providers.map(source => <option key={source.key}>{source.publisher}</option>)}
      </select>
      <button type="submit">搜索 / 刷新</button>
    </form>
    {status && <section className="provider-strip">
      {status.providers.map(source => <span key={source.key} className={source.enabled ? 'provider ready' : 'provider'}>
        {source.publisher} · {source.mode === 'simulated' ? '模拟数据' : source.enabled ? 'Feed 已配置' : '待授权或配置'}
      </span>)}
    </section>}
    {status?.wechat_configured && <section aria-label="微信推送测试">
      <div className="intel-toolbar">
        <input type="password" aria-label="管理令牌" placeholder="管理令牌" autoComplete="off" value={token} onChange={event => setToken(event.target.value)} />
        <button disabled={!token || sending || awaitingRetry} onClick={() => sendTest(false)}>发送微信测试</button>
        {deliveryState === 'failed' && <button disabled={!token || sending} onClick={() => sendTest(true)}>重试失败推送</button>}
      </div>
      {delivery && <p role="status">{deliveryLabels[deliveryState]} · 已尝试 {delivery.attempts} 次{delivery.error && ` · ${delivery.error}`}</p>}
      {wechatError && <p role="alert" className="intel-error">{wechatError}</p>}
    </section>}
    {error ? <div className="intel-error" role="alert">{error}</div> :
      loading ? <div className="intel-empty" role="status">正在读取新闻...</div> :
      items.length ? <section className="intel-list">
        {items.map(item => <article className="intel-card" key={item.id}>
          <div className="intel-card-top">
            <span>{item.publisher}{item.entitlement === 'simulated' && ' · 模拟数据'}</span>
            <span className={`priority ${item.alert_level}`}>{item.alert_level}</span>
          </div>
          <h2>{item.title_zh || item.title}</h2>
          <p>{item.summary_zh || item.title}</p>
          <div className="intel-card-bottom">
            <span>{new Date(item.published_at).toLocaleString()}</span>
            {item.url && <a href={item.url} target="_blank" rel="noreferrer">查看原文 ↗</a>}
          </div>
        </article>)}
      </section> : <div className="intel-empty">暂无匹配新闻。</div>}
  </main>;
}
