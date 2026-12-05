import { Megaphone, SlidersHorizontal, X } from 'lucide-react';
import Sheet from './Sheet.jsx';

export default function FiltersSheet({ f, setF, photo, onChannel, onClose, reset }) {
  const set = (k) => (e) => setF({ ...f, [k]: e.target.type === 'checkbox' ? e.target.checked : e.target.value });
  return (
    <Sheet title="Filters" subtitle="Sort and narrow the results" icon={<SlidersHorizontal size={20} />} onClose={onClose}>
      <label className="label" htmlFor="sort">Sort by</label>
      <select id="sort" className="input" value={f.sort} onChange={set('sort')}>
        <option value="match">{photo ? 'Best match' : 'Best match (most relevant)'}</option>
        <option value="price_asc">Price: low to high</option>
        <option value="price_desc">Price: high to low</option>
        <option value="new">Newest first</option>
      </select>

      <label className="label">Price range (INR)</label>
      <div className="row">
        <input className="input" inputMode="numeric" placeholder="Min" aria-label="Minimum price" value={f.min} onChange={(e) => setF({ ...f, min: e.target.value.replace(/\D/g, '') })} />
        <input className="input" inputMode="numeric" placeholder="Max" aria-label="Maximum price" value={f.max} onChange={(e) => setF({ ...f, max: e.target.value.replace(/\D/g, '') })} />
      </div>

      <label className="check" style={{ marginTop: 10 }}><input type="checkbox" checked={f.hideOut} onChange={set('hideOut')} />Hide sold-out products</label>
      <label className="check"><input type="checkbox" checked={f.priced} onChange={set('priced')} />Only products with a price</label>

      {!photo && (<>
        <span className="label">Channel</span>
        <button className="item" onClick={onChannel}><Megaphone size={18} color="var(--muted)" />
          <div className="name">{f.channel ? f.channel.title : 'All channels'}</div>
          {f.channel && <span role="button" tabIndex={0} aria-label="Clear channel" onClick={(e) => { e.stopPropagation(); setF({ ...f, channel: null }); }}><X size={16} /></span>}
        </button>
      </>)}

      <div className="row" style={{ marginTop: 18 }}>
        <button className="btn" onClick={reset}>Reset</button>
        <button className="btn primary" onClick={onClose}>Show results</button>
      </div>
    </Sheet>
  );
}
