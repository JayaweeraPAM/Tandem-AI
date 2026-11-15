"""Dev script: rebuild assets/reactbits/manifest.json.

Fetches each curated component's registry item (TS-TW variant) from reactbits.dev, reads its
dependencies and props, checks the hand-written usage snippets against those props, and writes
Tandem AI's own metadata. No React Bits source is written anywhere (see assets/reactbits/NOTICE.md).

    python tools/build_reactbits_manifest.py
"""
import datetime
import json
import os
import re
import sys
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from rb_props import extract_props  # noqa: E402

BASE = "https://reactbits.dev/r"
OUT = os.path.join(os.path.dirname(HERE), "assets", "reactbits", "manifest.json")

# id -> (category, weight, use_when, avoid_when, usage_snippet)
# weight: light = plain React/CSS; medium = needs gsap/motion or a small canvas; heavy = WebGL.
C = {}


def add(cid, cat, weight, use_when, avoid_when, snippet):
    C[cid] = (cat, weight, use_when, avoid_when, snippet)


# ── text animations ───────────────────────────────────────────────────────
add("SplitText", "text", "medium",
    "Hero headline entrance: letters or words stagger in on load or scroll.",
    "Long paragraphs; more than one per screen.",
    '<SplitText text="Roasted fresh, every morning" tag="h1" splitType="words" delay={40} className="text-5xl font-bold" />')
add("BlurText", "text", "medium",
    "Tagline or sub-heading that resolves from blur to sharp.",
    "Body copy; text that must be readable instantly.",
    '<BlurText text="Small batch coffee, slow brewed" animateBy="words" direction="top" delay={150} className="text-2xl" />')
add("GradientText", "text", "light",
    "Highlight one key word inside a heading with a moving gradient.",
    "Whole paragraphs; low-contrast colour pairs.",
    '<GradientText colors={["#f59e0b", "#fde68a", "#b45309"]} animationSpeed={6}>espresso</GradientText>')
add("CountUp", "text", "medium",
    "Stats and metrics (customers, years, awards) that count up when seen.",
    "Numbers that must be exact at first glance (prices).",
    '<CountUp to={12000} separator="," duration={2} className="text-4xl font-bold" />')
add("ScrollReveal", "text", "medium",
    "A large intro paragraph or pull-quote revealed word by word while scrolling.",
    "Short labels; content above the fold that must be readable at once.",
    '<ScrollReveal baseOpacity={0.1} enableBlur blurStrength={4}>We roast in small batches so every cup tastes like the first.</ScrollReveal>')
add("ShinyText", "text", "light",
    "Badges, eyebrow labels and CTA captions with a light sheen.",
    "Body text; many instances on one page.",
    '<ShinyText text="New seasonal blend" speed={3} />')
add("TextType", "text", "medium",
    "Typewriter effect cycling through short phrases under a hero headline.",
    "Anything longer than a short phrase; SEO-critical copy.",
    '<TextType text={["Roasted fresh.", "Brewed slow."]} showCursor cursorCharacter="|" className="text-xl" />')

# ── backgrounds (WebGL: heavy) ────────────────────────────────────────────
add("Aurora", "background", "heavy",
    "Calm glowing aurora behind a dark hero; premium, atmospheric.",
    "Light themes; pages with dense text over it; low-power devices.",
    '<div className="absolute inset-0 -z-10"><Aurora colorStops={["#b45309", "#f59e0b", "#78350f"]} amplitude={1} blend={0.5} speed={0.6} /></div>')
add("Particles", "background", "heavy",
    "Drifting particle field behind a hero or CTA band.",
    "Pages that already have another animated background.",
    '<div className="absolute inset-0 -z-10"><Particles particleCount={120} particleColors={["#fbbf24"]} speed={0.08} moveParticlesOnHover={false} /></div>')
add("DotGrid", "background", "heavy",
    "Interactive dot grid behind a hero or feature band; techy, playful.",
    "Content-heavy sections; touch-only audiences.",
    '<div className="absolute inset-0 -z-10"><DotGrid dotSize={4} gap={20} baseColor="#3a2a1a" activeColor="#f59e0b" proximity={120} /></div>')
add("RippleGrid", "background", "heavy",
    "Rippling grid for a technical or modern hero.",
    "Warm, organic brands; text-heavy sections.",
    '<div className="absolute inset-0 -z-10"><RippleGrid color="#f59e0b" variant="lines" cellSize={48} glow={0.5} /></div>')
add("Grainient", "background", "heavy",
    "Flowing grainy gradient wash behind a hero; warm and tactile.",
    "Sections that need a flat, quiet surface.",
    '<div className="absolute inset-0 -z-10"><Grainient speed={0.8} grainAmount={0.08} /></div>')
add("MetaBalls", "background", "heavy",
    "Liquid gradient blobs behind a hero; playful, organic.",
    "Serious or data-dense pages.",
    '<div className="absolute inset-0 -z-10"><MetaBalls color="#f59e0b" cursorBallColor="#fbbf24" ballCount={12} speed={0.3} /></div>')

# ── components ─────────────────────────────────────────────────────────────
add("SpotlightCard", "component", "light",
    "Feature, pricing or testimonial cards that light up under the pointer.",
    "Touch-only layouts without a static fallback style.",
    '<SpotlightCard className="p-6" spotlightColor="rgba(245,158,11,0.25)">\n  <h3 className="text-xl font-semibold">Single origin</h3>\n  <p>Traceable to the farm.</p>\n</SpotlightCard>')
add("TiltedCard", "component", "medium",
    "Product or menu image cards that tilt toward the cursor.",
    "Lists of many cards; text-only cards.",
    '<TiltedCard imageSrc="https://picsum.photos/seed/flatwhite/600/600" altText="Flat white" captionText="Flat white" containerHeight="320px" containerWidth="320px" imageHeight="320px" imageWidth="320px" rotateAmplitude={10} scaleOnHover={1.05} />')
add("Magnet", "component", "light",
    "Primary call-to-action button that is gently pulled toward the cursor.",
    "More than one or two per page; small tap targets.",
    '<Magnet padding={60} magnetStrength={3}><a href="#order" className="rounded-full bg-amber-500 px-6 py-3 font-semibold text-black">Order now</a></Magnet>')
add("LogoLoop", "component", "medium",
    "Marquee of partner, press or roaster logos with seamless looping.",
    "Fewer than 4 logos; content that must be read.",
    '<LogoLoop logos={[{ src: "/logos/a.svg", alt: "Partner A" }, { src: "/logos/b.svg", alt: "Partner B" }]} speed={100} logoHeight={28} gap={40} pauseOnHover fadeOut />')
add("Dock", "component", "medium",
    "App-style floating dock for quick links or social icons.",
    "Primary site navigation on content sites.",
    '<Dock items={[{ icon: <span>☕</span>, label: "Menu", onClick: () => {} }, { icon: <span>📍</span>, label: "Visit", onClick: () => {} }]} position="bottom" />')
add("MagicBento", "component", "medium",
    "Bento grid of feature cards with cursor-lit edges; features or product overview.",
    "Fewer than 4 items; long text per card.",
    '<MagicBento columns={4} theme="dark" items={[{ title: "Single origin", description: "Traceable to the farm.", colSpan: 2 }, { title: "Roasted daily", description: "Never older than 48h." }, { title: "Free shipping", description: "Over $30." }]} />')
add("Stepper", "component", "medium",
    "Multi-step flows: how it works, ordering steps, onboarding.",
    "A plain list of facts with no sequence.",
    '<Stepper initialStep={1} indicator="numbers">\n  <Step title="Choose beans"><p>Pick a roast.</p></Step>\n  <Step title="Grind"><p>Pick a grind.</p></Step>\n  <Step title="Enjoy"><p>Delivered fresh.</p></Step>\n</Stepper>')
add("AnimatedList", "component", "medium",
    "Menu items, FAQ questions or changelog rows that spring into view.",
    "Very long lists (50+ rows); tabular data.",
    '<AnimatedList items={[{ title: "Espresso", description: "$3.00" }, { title: "Flat white", description: "$4.50" }, { title: "Cold brew", description: "$5.00" }]} animation="pop" />')
add("StarBorder", "component", "medium",
    "A highlighted button or pill with a star travelling its outline.",
    "More than one per view; low-contrast surfaces.",
    '<StarBorder as="button" color="#f59e0b" duration={4}>Order now</StarBorder>')
add("BorderGlow", "component", "light",
    "Cards or panels with a soft glowing border that follows the cursor.",
    "Light themes; lists of many cards.",
    '<BorderGlow backgroundColor="#120F17"><div className="p-6">Seasonal menu</div></BorderGlow>')

# ── cursor / scroll effects (use lightly) ────────────────────────────────────
add("ClickSpark", "effect", "light",
    "Subtle spark burst on click; wrap the whole page once, for delight.",
    "Dense forms; pages where it distracts from the CTA.",
    '<ClickSpark sparkColor="#f59e0b" sparkCount={8}>{/* page content */}</ClickSpark>')
add("GlareHover", "effect", "light",
    "Glossy sweep on hover for product cards and images.",
    "Text blocks; touch-only audiences.",
    '<GlareHover glareColor="#ffffff" glareOpacity={0.4} width="320px" height="320px"><img src="/cup.jpg" alt="Cup" className="h-full w-full object-cover" /></GlareHover>')
add("AnimatedContent", "effect", "medium",
    "Scroll-reveal wrapper for any section (slide in from below).",
    "Above-the-fold content that must show immediately.",
    '<AnimatedContent distance={80} direction="vertical" duration={0.8}><section>...</section></AnimatedContent>')
add("FadeContent", "effect", "medium",
    "Scroll-reveal wrapper that fades content in (optionally from blur).",
    "Above-the-fold content that must show immediately.",
    '<FadeContent blur duration={1}><section>...</section></FadeContent>')
add("ScrollVelocity", "effect", "medium",
    "Large marquee text band whose speed follows scroll velocity between sections.",
    "Important copy; reduced-motion users without a static fallback.",
    '<ScrollVelocity baseVelocity={-3}>Fresh roasted • Small batch • </ScrollVelocity>')

# Props the automatic extractor cannot read (compound/generic types).
PROPS_OVERRIDE = {
    "Stepper": [("children", "Step elements", None), ("initialStep", "number", "1"),
                ("step", "number", None), ("onStepChange", "(step:number)=>void", None),
                ("onFinalStepCompleted", "()=>void", None),
                ("indicator", "'numbers' | 'dots' | 'bars'", None),
                ("orientation", "'horizontal' | 'vertical'", None),
                ("transition", "'slide' | 'fade' | 'none'", None), ("linear", "boolean", None)],
    "StarBorder": [("as", "ElementType", "'button'"), ("children", "ReactNode", None),
                   ("color", "string", None), ("trailColor", "string", None),
                   ("duration", "number", None), ("thickness", "number", None),
                   ("radius", "number", None), ("stars", "number", None),
                   ("glow", "number", None), ("sparkle", "boolean", None),
                   ("theme", "'dark' | 'light'", None), ("backgroundColor", "string", None),
                   ("textColor", "string", None), ("borderColor", "string", None)],
}
DOM_PROPS = {"className", "style", "children", "key", "id", "href", "src", "alt", "width", "height",
             "onClick", "label", "title", "description", "icon", "items", "colSpan"}


def fetch(name):
    req = urllib.request.Request(f"{BASE}/{name}-TS-TW.json",
                                 headers={"User-Agent": "TandemAI/1.0"})
    with urllib.request.urlopen(req, timeout=40) as r:
        return json.load(r)


def main():
    comps = []
    for cid, (cat, weight, use_when, avoid_when, snippet) in C.items():
        item = fetch(cid)
        src = item["files"][0]["content"]
        webgl = "webgl" in src.lower() or "three" in (item.get("dependencies") or []).__str__()
        assert (weight == "heavy") == bool(webgl), f"{cid}: weight {weight} vs webgl={webgl}"
        if cid in PROPS_OVERRIDE:
            props = [{"name": n, "type": t, "default": d} for n, t, d in PROPS_OVERRIDE[cid]]
        else:
            props = extract_props(src, cid, limit=40)
        known = {p["name"] for p in props} | DOM_PROPS | {"children"}
        m = re.match(r"\s*(?:<div[^>]*>)?\s*<%s\b(.*?)(?:/>|>)" % cid, snippet, re.S)
        attrs = set(re.findall(r"(\w+)=", m.group(1) if m else ""))
        bad = [a for a in attrs if a not in known]
        assert not bad, f"{cid}: snippet uses unknown props {bad}"
        exports_default = "export default" in src
        named = sorted(set(re.findall(r"export\s+(?:function|const)\s+(Step)\b", src)))
        imp = (f"import {cid}{', { ' + ', '.join(named) + ' }' if named else ''} "
               f"from './components/reactbits/{cid}'")
        comps.append({
            "id": cid, "category": cat,
            "file": f"src/components/reactbits/{cid}.tsx",
            "registry": f"{cid}-TS-TW",
            "deps": list(item.get("dependencies") or []),
            "props": props[:16],
            "weight": weight,
            "use_when": use_when, "avoid_when": avoid_when,
            "import": imp if exports_default else imp.replace(f"import {cid}", f"import {{ {cid} }}"),
            "usage_snippet": snippet,
        })
        print(f"{cid:16} {weight:6} deps={len(item.get('dependencies') or [])} props={len(props)}")
    out = {
        "version": 1, "generated": datetime.date.today().isoformat(),
        "variant": "TS-TW", "registry_base": BASE,
        "license": "MIT + Commons Clause (source is NOT bundled; fetched on demand, see NOTICE.md)",
        "components": comps,
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2, ensure_ascii=False)
        f.write("\n")
    print(f"wrote {OUT}: {len(comps)} components, "
          f"{sum(1 for c in comps if c['weight'] == 'heavy')} heavy")


if __name__ == "__main__":
    main()
