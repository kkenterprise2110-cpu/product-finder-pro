import { memo, useEffect, useRef, useState } from 'react';
import { Check, ChevronDown, Copy, ExternalLink, ImageOff, ScanSearch } from 'lucide-react';
import { formatPrice, timeAgo } from '../lib/format';
import { cachedThumb, loadThumb } from '../lib/thumbs';

function Thumb({ p }) {
  const ref = useRef(null);
  const [src, setSrc] = useState(() => cachedThumb(p.channel_id, p.message_id) || null);
  const [on, setOn] = useState(!!src);
  useEffect(() => {
    if (src || !p.has_image) return;
    const el = ref.current;
    const ctrl = new AbortController();
    const io = new IntersectionObserver(([e]) => {
      if (!e.isIntersecting) return;
      io.disconnect();
      loadThumb(p.channel_id, p.message_id, ctrl.signal).then((u) => u && setSrc(u));
    }, { rootMargin: '500px' });
    io.observe(el);
    return () => { io.disconnect(); ctrl.abort(); };
  }, [p.channel_id, p.message_id, p.has_image, src]);
  return (
    <div className="thumb" ref={ref}>
      {p.tiny && !on && <img className="blur" src={p.tiny} alt="" />}
      {src && <img className={`sharp${on ? ' on' : ''}`} src={src} alt={p.title} decoding="async" onLoad={() => setOn(true)} />}
      {!p.tiny && !src && <ImageOff size={28} />}
    </div>
  );
}

function ProductCard({ p, onSimilar, showMatch }) {
  const [open, setOpen] = useState(false);
  const [copied, setCopied] = useState(false);
  const out = !p.in_stock;
  const price = formatPrice(p.price);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(`${p.title}${price ? ` - ${price}` : ''}${p.link ? `\n${p.link}` : ''}`);
      setCopied(true); setTimeout(() => setCopied(false), 1400);
    } catch { /* clipboard blocked */ }
  };
  return (
    <article className={`card${out ? ' out' : ''}`}>
      <div style={{ position: 'relative' }}>
        <Thumb p={p} />
        <div className="badges">
          <span className={`badge ${out ? 'out' : 'in'}`}>{out ? 'Sold out' : 'In stock'}</span>
          {showMatch && p.group === 'same' && <span className="badge same">Same colour</span>}
          {showMatch && p.group === 'other' && <span className="badge other">Other colour</span>}
          {showMatch && p.group === 'similar' && <span className="badge sim">Similar</span>}
        </div>
      </div>
      <div className="body">
        {price ? <div className="price">{price}</div> : <div className="price none">No price</div>}
        <div className="title" title={p.title}>{p.title}</div>
        <div className="sub"><span title={p.channel}>{p.channel}</span><span>{timeAgo(p.posted_at)}</span></div>
        {open && p.text && <pre className="raw">{p.text}</pre>}
        <div className="actions">
          {p.link && <a className="btn sm" href={p.link} target="_blank" rel="noopener noreferrer" aria-label="Open in Telegram"><ExternalLink size={15} /><span className="lbl">Open</span></a>}
          <button className="btn sm" onClick={copy} aria-label="Copy name, price and link">{copied ? <Check size={15} /> : <Copy size={15} />}</button>
          {p.has_image && <button className="btn sm" onClick={() => onSimilar(p)} aria-label="Find the same product in other channels"><ScanSearch size={15} /></button>}
          {p.text && <button className="btn sm" onClick={() => setOpen(!open)} aria-expanded={open} aria-label="Show full post"><ChevronDown size={15} style={{ transform: open ? 'rotate(180deg)' : 'none' }} /></button>}
        </div>
      </div>
    </article>
  );
}

export default memo(ProductCard);

export function CardSkeleton() {
  return (
    <div className="card" aria-hidden="true">
      <div className="thumb skeleton" style={{ borderRadius: 0 }} />
      <div className="body">
        <div className="skeleton" style={{ height: 22, width: '45%' }} />
        <div className="skeleton" style={{ height: 14 }} />
        <div className="skeleton" style={{ height: 14, width: '70%' }} />
        <div className="skeleton" style={{ height: 38, marginTop: 8 }} />
      </div>
    </div>
  );
}
