Tandem installed `src/styles/tandem-ui.css`: a tested design system for this app (the colours, fonts, spacing
and radius of the design brief are already its tokens). Every page must look like one product, so:

- Import it ONCE, first, in `src/main.jsx`: `import './styles/tandem-ui.css';` (never edit that file; put
  app-specific additions in `src/styles/app.css`, using only `var(--...)` tokens).
- Build every screen from these classes. No hardcoded colours (#hex / rgb) anywhere in JSX or CSS: use
  `var(--accent)`, `var(--text)`, `var(--muted)`, `var(--surface)`, `var(--border)`, `var(--success)`,
  `var(--warning)`, `var(--danger)`, `var(--info)`. Inline `style={{...}}` only for dynamic values (a progress
  width, a chart height, a drag position).
- Feature components live in `src/components/<feature>/` (e.g. `components/kanban/KanbanColumn.jsx`); pages in
  `src/pages/` stay short and compose them. Never create an empty folder.
- Build only the pages the request names: no extra pages, routes or nav items.

Classes:
- Shell: `.app` > `.sidebar` (`.sidebar-brand` `.logo-mark`, `.sidebar-section`, `.nav-item` + `.is-active`,
  `.sidebar-footer`) + `.app-main` > `.topbar` (`.menu-toggle` `.search` `.spacer` `.icon-btn` `.dot` `.avatar`)
  + `<main>`. Below 1024px the sidebar is a drawer: toggle `.is-open` on `.sidebar` and `.scrim`.
- Page: `.page` > `.page-header` (h1, `.page-subtitle`, `.page-actions`) then `.toolbar`, `.grid-2/3/4`
  (`.span-2`), `.stack`, `.row`, `.row-between`, `.divider`.
- Public pages without the sidebar shell: `.container` centres the content and keeps the side margins.
- Text over a photo (hero, image tile, backdrop): `.on-photo` on that element, so it stays readable in both themes.
- Cards: `.card` (`.is-interactive`), `.card-header` `.card-title` `.card-subtitle` `.card-footer`;
  stats: `.card.stat-card` > `.stat-label` (`.stat-icon`) `.stat-value` `.stat-delta.up|.down`; `.chart`.
- Buttons: `.btn` + `.btn-primary|-secondary|-ghost|-danger`, sizes `.btn-sm|-lg`, `.btn-icon`, `.btn-block`.
- Badges: `.badge` + `.badge-neutral|-accent|-success|-warning|-danger|-info`; priorities `.priority-low|medium|high|urgent`;
  filters `.chip` (`.is-active`); `.segmented` (list/board switch).
- Forms: `.form-grid` > `.field` (label, `.input|.select|.textarea`, `.hint`, `.field-error`; `.has-error`),
  `.form-actions`; `.toggle` (`<label class="toggle"><input type="checkbox"><span></span></label>`), `.setting-row`.
- Navigation in a page: `.tabs` > `.tab` (`.is-active`); menus `.dropdown` > `.menu` > `.menu-item` `.menu-sep`.
- Data: `.table-wrap` > `.table`; `.list` > `.list-row` (`.grow` `.title` `.meta`, `.is-done`), `.checkbox`
  (`.is-checked`), `.progress > span` (width inline), `.activity` > `.activity-item`, `.avatar` (`-sm|-lg`),
  `.avatar-stack`.
- Kanban: `.kanban` > `.kanban-col` (`.is-dragover`) > `.kanban-col-header` (`.count`) + `.kanban-card`
  (`.is-dragging`, `.title`).
- Calendar: `.calendar-grid` > `.calendar-weekday` ×7 + `.calendar-day` (`.is-today` `.is-outside`, `.date`)
  > `.calendar-event` (`.is-overdue`).
- Overlays: `.modal-backdrop` > `.modal` (`.modal-lg`) > `.modal-header` `.modal-body` `.modal-footer`;
  `.drawer` > `.drawer-body`; `.toast-stack` > `.toast.success|.error|.info`.
- States: `.empty-state` (icon, h3, p, a `.btn`), `.skeleton`, `.muted`, `.small`.

Shell (layouts/AppLayout.jsx):
```jsx
<div className="app">
  <aside className={`sidebar ${open ? 'is-open' : ''}`}>
    <div className="sidebar-brand"><span className="logo-mark">NF</span>NexusFlow</div>
    {nav.map(n => <NavLink key={n.to} to={n.to} className={({isActive}) => `nav-item ${isActive ? 'is-active' : ''}`}><n.icon />{n.label}</NavLink>)}
    <div className="sidebar-footer">...</div>
  </aside>
  <div className={`scrim ${open ? 'is-open' : ''}`} onClick={() => setOpen(false)} />
  <div className="app-main">
    <header className="topbar"><button className="icon-btn menu-toggle" aria-label="Menu" onClick={() => setOpen(true)}><Menu /></button>
      <label className="search"><Search size={16} /><input placeholder="Search..." /></label><span className="spacer" />
      <button className="btn btn-primary"><Plus />New</button></header>
    <main><Outlet /></main>
  </div>
</div>
```

Page:
```jsx
<div className="page">
  <header className="page-header">
    <div><h1>Projects</h1><p className="page-subtitle">6 active projects</p></div>
    <div className="page-actions"><button className="btn btn-primary"><Plus />New project</button></div>
  </header>
  <div className="grid-4">{stats.map(s => <div className="card stat-card" key={s.label}>
    <div className="stat-label">{s.label}<span className="stat-icon"><s.icon /></span></div>
    <div className="stat-value">{s.value}</div><div className={`stat-delta ${s.up ? 'up' : 'down'}`}>{s.delta}</div></div>)}</div>
  <div className="grid-3">{projects.map(p => <ProjectCard key={p.id} project={p} />)}</div>
</div>
```
