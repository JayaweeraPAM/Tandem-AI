TANDEM BASE KIT (already in .tandem/kit/ - Tandem's folder; never edit, copy or move these files, and never write
your own copy into the project; Tandem merges them into styles.css and script.js when the build is done):
- tandem-base.css: design tokens + reset, layout and every component below. Link it FIRST, then styles.css.
- tandem-base.js: mobile nav, scroll reveal, filter chips, form validation, theme toggle, footer year. Load with defer.
Build index.html from these classes. styles.css is ONLY for small brand touches (under ~80 lines): never redefine
these components, never write :root or theme colours, use var(--accent) etc. script.js only for page-specific behaviour
the kit does not cover (often not needed at all).

<head>: <meta charset="utf-8"> <meta name="viewport" content="width=device-width, initial-scale=1"> <title>,
  <meta name="description">, the font <link> tags from the spec, then
  <link rel="stylesheet" href=".tandem/kit/tandem-base.css"><link rel="stylesheet" href="styles.css">
  <script src=".tandem/kit/tandem-base.js" defer></script>   (and <script src="script.js" defer></script> if you write one)
<html lang="en" class="no-js">

SKELETON (copy the structure, fill with the spec's copy):
<a class="skip-link" href="#main">Skip to content</a>
<header class="site-header"><div class="container nav-wrap">
  <a class="logo" href="#top">Name</a>
  <button class="nav-toggle" aria-expanded="false" aria-controls="site-nav" aria-label="Open menu"><span></span><span></span><span></span></button>
  <nav id="site-nav" class="site-nav" aria-label="Main"><ul><li><a href="#menu">Menu</a></li> ... <li><a class="btn btn--sm" href="#visit">CTA</a></li></ul></nav>
</div></header>
<main id="main">
<section class="hero" id="top">                       <!-- photo hero: dark scrim + light text are automatic -->
  <img class="hero-media" src="images/hero-960.jpg" alt="..." width="1600" height="900" fetchpriority="high">
  <div class="container hero-content"><h1>Headline</h1><p class="hero-lead">One line.</p>
    <div class="hero-actions"><a class="btn" href="#menu">Primary</a><a class="btn btn--ghost" href="#visit">Secondary</a></div></div>
</section>
  (split hero instead: <section class="hero hero--split"><div class="container hero-inner"><div class="hero-content">...</div>
   <figure class="hero-media"><img ...></figure></div></section>)
<section class="section" id="menu"><div class="container">
  <div class="section-head"><p class="eyebrow">Small label</p><h2>Title</h2><p class="section-lead">Intro.</p></div>
  <div class="chips" data-filter-target="#menu-grid" role="group" aria-label="Filter">
    <button class="chip" data-filter="all">All</button><button class="chip" data-filter="hot">Hot</button>...</div>
  <div class="card-grid" id="menu-grid">
    <article class="card reveal" data-category="hot"><div class="card-media"><img src="images/x-480.jpg" alt="..." width="480" height="360" loading="lazy"><span class="tag">Popular</span></div>
      <div class="card-body"><div class="card-top"><h3>Name</h3><span class="price">£3.20</span></div><p>Description.</p></div></article>
  </div></div></section>
<section class="section section--alt" id="story"><div class="container split">
  <div class="reveal"><p class="eyebrow">..</p><h2>..</h2><p>..</p>
    <ul class="stats"><li class="stat"><strong class="stat-value">6</strong><span class="stat-label">Years open</span></li>...</ul></div>
  <figure class="split-media reveal"><img src="images/y-480.jpg" alt="..." width="480" height="600" loading="lazy"></figure>
</div></section>                                        <!-- add split--reverse to put the photo first -->
<section class="section" id="flowers"><div class="container"><div class="section-head">..</div>
  <div class="strip"><article class="card reveal">..same card markup..</article>...</div></div></section>
<section class="section section--alt" id="visit"><div class="container info-grid">
  <div class="panel"><h2>..</h2><table class="hours"><caption>Opening hours</caption><tbody><tr><th scope="row">Mon-Fri</th><td>7:00-18:00</td></tr>...</tbody></table><address>..</address></div>
  <form class="panel form-grid" data-validate novalidate>
    <div class="field"><label for="name">Name</label><input id="name" name="name" required data-label="Name" autocomplete="name"><p class="field-error"></p></div>
    <div class="field"><label for="email">Email</label><input id="email" name="email" type="email" required data-label="Email" autocomplete="email"><p class="field-error"></p></div>
    <div class="field field--full"><label for="msg">Message</label><textarea id="msg" name="message" required minlength="10" data-label="Message"></textarea><p class="field-error"></p></div>
    <div class="form-actions"><button class="btn" type="submit">Send</button></div>
    <p class="form-success" hidden>Thanks! We'll be in touch.</p>
  </form></div></section>
</main>
<footer class="site-footer"><div class="container"><div class="footer-grid"><div><a class="logo" href="#top">Name</a><p>..</p></div>
  <div><h3>Visit</h3><ul><li>..</li></ul></div><div><h3>Follow</h3><ul><li><a href="#">Instagram</a></li></ul></div></div>
  <p class="footer-bottom">© <span data-year></span> Name.</p></div></footer>
Other helpers: .section-head--left, .eyebrow, .muted, .btn--ghost, .btn--sm, .panel, .theme-toggle[data-theme-toggle],
.reveal (fade-up on scroll). Use only sections the spec asks for, in its order.
