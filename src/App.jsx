// language: javascriptreact, file: src/App.jsx
import { useEffect, useState, useCallback } from 'react';

// ---- small components ------------------------------------------------------
const Loader = () => <div className="loader">loading…</div>;
const ErrorBox = ({ msg }) => <div className="err">{msg}</div>;

function Card({ item, onClick }) {
  return (
    <div className="card" onClick={onClick}>
      <div
        className="thumb"
        style={item.thumb ? { backgroundImage: `url('${item.thumb}')` } : undefined}
      />
      <div className="meta">
        <div className="name">{item.name}</div>
      </div>
    </div>
  );
}

function Player({ src, onClose }) {
  return (
    <div className="player-wrap">
      <button className="player-close" onClick={onClose}>close</button>
      <video src={src} controls playsInline autoPlay />
    </div>
  );
}

// ---- views -----------------------------------------------------------------
function MenuView({ onPick, onSearch }) {
  const [menu, setMenu] = useState(null);
  useEffect(() => {
    fetch('/api/menu').then(r => r.json()).then(setMenu).catch(() => setMenu([]));
  }, []);
  if (!menu) return <Loader />;
  return (
    <div className="menu">
      {menu.map(item => (
        <a
          key={item.key}
          href="#"
          onClick={e => {
            e.preventDefault();
            if (item.key === 'SEARCH') onSearch();
            else onPick(item);
          }}
        >
          {item.label}
        </a>
      ))}
    </div>
  );
}

function ListView({ item, onPick }) {
  const [data, setData] = useState(null);
  const [err, setErr] = useState(null);
  useEffect(() => {
    fetch(`/api/list?url=${encodeURIComponent(item.url)}&type=${encodeURIComponent(item.key)}`)
      .then(r => r.json())
      .then(d => d.error ? setErr(d.error) : setData(d))
      .catch(e => setErr(e.message));
  }, [item]);
  if (err) return <ErrorBox msg={err} />;
  if (!data) return <Loader />;
  return (
    <div className="grid">
      {data.items.map(p => (
        <Card key={p.url} item={p} onClick={() => onPick(p)} />
      ))}
    </div>
  );
}

function CatView({ item, kind, onPickList, onPlay }) {
  const [data, setData] = useState(null);
  const [err, setErr] = useState(null);
  useEffect(() => {
    fetch(`/api/cat?url=${encodeURIComponent(item.url)}`)
      .then(r => r.json())
      .then(d => d.error ? setErr(d.error) : setData(d))
      .catch(e => setErr(e.message));
  }, [item]);
  if (err) return <ErrorBox msg={err} />;
  if (!data) return <Loader />;
  if (!data.items?.length) return <ErrorBox msg="no items" />;
  return (
    <div className="grid">
      {data.items.map(it => (
        <Card
          key={it.url}
          item={it}
          onClick={() => {
            if (it.url.includes('/view/')) onPlay(it);
            else onPickList({ key: kind, label: it.name, url: it.url });
          }}
        />
      ))}
    </div>
  );
}

// ---- app shell -------------------------------------------------------------
export default function App() {
  // stack entries: { type: 'menu' | 'list' | 'cat', label, payload }
  const [stack, setStack] = useState([{ type: 'menu', label: 'menu' }]);
  const [searchOpen, setSearchOpen] = useState(false);
  const [searchQ, setSearchQ] = useState('');
  const [player, setPlayer] = useState(null);

  const top = stack[stack.length - 1];

  const push = useCallback(entry => {
    setStack(s => [...s, entry]);
  }, []);

  const back = useCallback(() => {
    setStack(s => (s.length > 1 ? s.slice(0, -1) : s));
  }, []);

  const playVideo = useCallback(async item => {
    try {
      const r = await fetch(`/api/video?url=${encodeURIComponent(item.url)}`);
      const d = await r.json();
      if (!r.ok) throw new Error(d.error || r.statusText);
      setPlayer(`/proxy?url=${encodeURIComponent(d.url)}`);
    } catch (e) {
      alert('stream error: ' + e.message);
    }
  }, []);

  const submitSearch = useCallback(() => {
    const q = searchQ.trim().replace(/\s+/g, '-').toLowerCase();
    if (!q) return;
    const url = `https://area51.porn/tags/${encodeURIComponent(q)}/`;
    setSearchOpen(false);
    push({ type: 'list', label: `Search: ${q}`, payload: { key: 'SEARCH', label: `Search: ${q}`, url } });
  }, [searchQ, push]);

  let body;
  if (top.type === 'menu') {
    body = (
      <MenuView
        onPick={item => push({ type: 'list', label: item.label, payload: item })}
        onSearch={() => setSearchOpen(true)}
      />
    );
  } else if (top.type === 'list') {
    body = (
      <ListView
        item={top.payload}
        onPick={p => push({ type: 'cat', label: p.name, payload: { page: p, kind: top.payload.key } })}
      />
    );
  } else {
    body = (
      <CatView
        item={top.payload.page}
        kind={top.payload.kind}
        onPickList={item => push({ type: 'list', label: item.label, payload: item })}
        onPlay={playVideo}
      />
    );
  }

  return (
    <>
      <header>
        <h1>AREA51</h1>
        <span className="crumb">{top.label}</span>
        {stack.length > 1 && (
          <button className="back" onClick={back}>← back</button>
        )}
      </header>

      <main>
        {searchOpen && (
          <div className="search">
            <input
              autoFocus
              value={searchQ}
              onChange={e => setSearchQ(e.target.value)}
              onKeyDown={e => e.key === 'Enter' && submitSearch()}
              placeholder="search tag…"
            />
            <button onClick={submitSearch}>search</button>
          </div>
        )}
        {body}
      </main>

      {player && <Player src={player} onClose={() => setPlayer(null)} />}
    </>
  );
}
