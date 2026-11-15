# UI/UX design playbook

Apply this to every page you plan or build. Decide once, then stay consistent.

## 1. Layout and spacing
- One spacing scale only: 4, 8, 12, 16, 24, 32, 48, 64, 96, 128 px (Tailwind: 1, 2, 3, 4, 6, 8, 12, 16, 24, 32).
- Section padding: 64-96 px vertical on mobile, 96-128 px on desktop. Same value for every section.
- Content width: max 1200 px for layouts, 65-75 characters (about 680 px) for reading text. Center it, with 16-24 px side padding on mobile.
- Use a 12-column grid on desktop, 4 on mobile. Cards in a row share equal height and equal gap (16-24 px).
- Group related things closer than unrelated things (proximity). Align to one left edge per section.
- One primary focal point per screen. Whitespace is a feature; do not fill it.

## 2. Typography
- Scale (px, desktop / mobile): display 64/40, h1 48/32, h2 36/28, h3 24/20, body 16-18/16, small 14, caption 12.
- Line height: headings 1.1-1.2, body 1.5-1.7. Letter-spacing -0.02em on large headings.
- Max two font families: one for headings, one for body. Max three weights (400, 500/600, 700).
- Pairings that work: Fraunces + Inter (warm, editorial); Space Grotesk + Inter (tech); DM Serif Display + DM Sans (hospitality, retail); Sora + Inter (SaaS); Playfair Display + Source Sans 3 (luxury); Manrope alone (clean product).
- Load from Google Fonts with display=swap. Use fluid sizes: font-size: clamp(2rem, 5vw, 4rem) for hero headings.

## 3. Color tokens
Define tokens once (CSS variables or Tailwind theme) and never hard-code colors in components.
- Neutrals: bg, surface, surface-2, border, text, text-muted.
- Brand: primary, primary-hover, accent (one accent only).
- State: success, warning, danger.
- Dark: bg #0B0B0F, surface #141418, surface-2 #1B1B21, border #28282F, text #F5F5F7, text-muted #9C9CA6.
- Light: bg #FFFFFF, surface #F7F7F8, border #E4E4E7, text #18181B, text-muted #52525B.
- Palette rule: 60% neutral, 30% secondary surface, 10% brand/accent. Pick the brand color from the subject (coffee: amber/espresso brown; wellness: sage; fintech: deep blue).
- Match the theme to the subject and audience; do not default to dark purple gradients.

## 4. Contrast and accessibility (non-negotiable)
- Text contrast at least 4.5:1 (3:1 for text 24 px and larger). Check text over images and gradients; add a scrim.
- Never convey meaning by color alone. Visible focus ring on every interactive element (focus-visible, 2 px, offset 2 px).
- Tap targets at least 44x44 px. Links look like links. Buttons say what they do ("Order a bag", not "Submit").
- Semantic HTML: one h1, ordered headings, header/nav/main/section/footer, button vs a used correctly, alt text on every meaningful image, labels on every input.
- Respect prefers-reduced-motion: disable or simplify every animation.

## 5. Section patterns
- Hero: one headline (6-10 words), one supporting sentence, one primary CTA and one secondary link, one strong visual. Nav stays simple (logo, 3-5 links, one CTA).
- Social proof strip: 4-6 logos or one rating line, directly under the hero.
- Features: 3-6 cards, icon or image, 3-6 word title, one sentence. Never more than two lines of body text per card.
- How it works: 3 numbered steps with one line each.
- Pricing: 2-4 plans, the recommended plan visually raised, price large, 4-6 bullet points, one button each; monthly/yearly toggle only if both exist.
- Testimonials: 3 quotes with name, role and photo or initials; quotes under 30 words.
- FAQ: 5-8 questions in an accordion, answers under 50 words.
- Final CTA band: one sentence and one button, high contrast, repeats the hero action.
- Footer: logo, 3-4 link groups, contact and social, legal line. Quiet colors.

## 6. Responsive rules
- Design mobile first: single column, then 2 columns at 640 px, 3-4 at 1024 px.
- Breakpoints: 640, 768, 1024, 1280. Test 375 px width: no horizontal scroll, nothing clipped.
- Navigation collapses to a menu button below 768 px. Images use object-fit: cover and fixed aspect ratios.
- Stack hero text above the visual on mobile. Reduce section padding by about 25% on mobile.

## 7. Motion
- Motion explains or delights; it never blocks. 150-300 ms for UI feedback, 400-800 ms for entrances, ease-out for entering, ease-in for leaving.
- One signature motion moment (usually the hero). Everything else is subtle: fade, 8-16 px rise, small scale on hover (1.02-1.05).
- Animate transform and opacity only. Stagger lists by 40-80 ms. Do not animate everything on scroll.
- Animated or WebGL effects need a static fallback and must not hurt text legibility.

## 8. Anti-patterns (never do these)
- Generic purple-to-blue gradients, glassmorphism everywhere, stock-photo-looking emptiness.
- Walls of text; paragraphs over 5 lines; centered long text.
- Inconsistent spacing, radii or shadow styles between sections; more than two fonts.
- Low-contrast gray text on gray, text over busy images without a scrim, tiny 12 px body text.
- Several competing CTAs; links that say "click here"; carousels that hide key content.
- Placeholder lorem ipsum, broken images, emoji as icons in a professional layout.
- Every section using the same card grid; no visual hierarchy; ten animated effects on one page.
- Fixed pixel widths that break on mobile.

## 9. Final check before finishing
Spacing from the scale; two fonts; contrast passes; one h1; focus visible; 375 px has no horizontal scroll; reduced motion respected; no console errors; real copy and working images.
