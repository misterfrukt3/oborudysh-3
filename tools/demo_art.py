"""Small original vector pictograms for the fictitious rental catalogue."""

from pathlib import Path

TEMPLATE = """<svg width="320" height="210" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 320 210">
<defs>
 <linearGradient id="top" x1="0" x2="0.9" y1="0" y2="1"><stop stop-color="#bdb6da"/><stop offset="1" stop-color="#52476c"/></linearGradient>
 <linearGradient id="case" x1="0" x2="1" y1=".1" y2=".6"><stop stop-color="#575277"/><stop offset=".58" stop-color="#302944"/><stop offset="1" stop-color="#1b1730"/></linearGradient>
 <linearGradient id="metal" x1=".1" x2=".8" y1=".3" y2=".9"><stop stop-color="#aaa7c8"/><stop offset=".27" stop-color="#46425d"/><stop offset=".67" stop-color="#141327"/><stop offset="1" stop-color="#554e6a"/></linearGradient>
 <linearGradient id="light"><stop stop-color="#faf5ff"/><stop offset=".4" stop-color="#e0b4ff"/><stop offset="1" stop-color="#8f6dff"/></linearGradient>
 <radialGradient id="glass" cx=".62" cy=".36" r=".75"><stop stop-color="#7edcf4"/><stop offset=".18" stop-color="#7557ce"/><stop offset=".59" stop-color="#271660"/><stop offset="1" stop-color="#141326"/></radialGradient>
 <radialGradient id="shadow"><stop stop-color="#412078" stop-opacity=".38"/><stop offset="1" stop-color="#442378" stop-opacity="0"/></radialGradient>
</defs>
<ellipse cx="153" cy="183" rx="125" ry="17" fill="url(#shadow)"/>
<g fill="url(#case)" stroke="#211938" stroke-width="2.4" stroke-linejoin="round" stroke-linecap="round">ART</g></svg>"""


def lens(x, y, r):
    return f"""<g transform="translate({x} {y}) scale({r / 50} 1)" >
    <circle r="50" fill="#17132d"/><circle r="47" stroke="#675f82"/><circle r="41" fill="#161126"/>
    <circle r="36" fill="url(#metal)"/><circle r="32" fill="url(#glass)" stroke="#0f0b20"/>
    <circle r="23" fill="url(#glass)"/><circle r="15" fill="#17204c"/>
    <circle cx="13" cy="-13" r="8" fill="#ccf3ff" stroke="none" opacity=".8"/>
    <path d="M-26 5 Q-20 23 -4 25" stroke="#d682fa" fill="none" stroke-width="3"/>
    <path d="M-25 -33 Q-11 -42 4 -41" stroke="#a79dc2" fill="none" stroke-width="1.5"/></g>"""


def tripod():
    return """<path d="M160 65 V120 M160 91 L90 170 M160 91 L221 177 M160 91 L150 180" stroke-width="10"/>
    <path d="M161 65 V100 M160 91 L92 170 M160 91 L223 177 M160 91 L152 180" stroke="#766e96" stroke-width="3"/>
    <path d="M120 133 l7 5 M191 144 l9 -5 M149 134 h9" stroke="#bf8cff" stroke-width="6"/>"""


def draw():
    arts = {
        "camera": """<g transform="rotate(-7 156 112)"><path d="M41 72 L77 53 H115 L132 34 H185 L201 53 H245 Q257 53 260 65 L260 135 L230 155 L76 139Z" fill="url(#top)"/>
        <path d="M46 76 L78 61 H116 L129 48 H166 L179 65 H222 Q232 65 232 76 V146 Q232 158 218 158 H57 Q41 158 41 143 V83Z"/>
        <path d="M232 72 L259 59 V133 L232 154Z" fill="#15122a"/>
        <path d="M41 83 Q39 70 52 68 H88 Q103 69 102 82 V145 Q101 162 89 162 H56 Q42 162 41 147Z" fill="url(#case)"/>
        <ellipse cx="76" cy="61" rx="17" ry="6" fill="#aaa0c4"/><rect x="208" y="46" width="31" height="11" rx="3"/><ellipse cx="223" cy="46" rx="16" ry="4" fill="#83809e"/>
        <path d="M140 47 H164" stroke="#e5deff" stroke-width="4"/><path d="M204 78 H221" stroke="#fff" stroke-width="3"/>
        <path d="M57 83 V138" stroke="#8e81b2" stroke-width="3"/><circle cx="111" cy="81" r="4" fill="#ffb356"/>
        <circle cx="173" cy="112" r="51" fill="#a882fd"/><path d="M174 63 L143 74 L129 159 L172 163 Q218 161 218 113Z" fill="url(#metal)"/>
        """
        + lens(150, 122, 46)
        + "</g>",
        "lens": """<g transform="rotate(-18 160 110)"><path d="M110 39 H224 Q271 99 224 160 H110Z" fill="url(#metal)"/>
        <path d="M193 40 Q236 105 193 159 M178 40 Q221 105 178 159" stroke="#17112d" stroke-width="9"/>
        <path d="M147 40 Q190 105 147 159" stroke="#ad82f6" stroke-width="5"/>
        <path d="M204 40 Q247 105 204 159" stroke="#737187" stroke-width="3"/>
        <rect x="173" y="70" width="24" height="11" rx="3" fill="#eee7ff"/>
        """
        + lens(113, 100, 47).replace("1)", "1.21)")
        + "</g>",
        "battery": """<g transform="rotate(13 150 100)"><path d="M91 48 L136 22 H224 L184 48Z" fill="url(#top)"/>
        <path d="M184 48 L224 22 V148 L184 176Z" fill="#211935"/>
        <rect x="91" y="47" width="94" height="130" rx="9"/>
        <path d="M107 74 H166 M107 84 H148 M107 145 H165 M107 154 H142" stroke="#ccc1f1" stroke-width="4"/>
        <path d="M145 90 L125 118 H137 L128 138 L154 108 H141Z" fill="#cfa7ff" stroke="none"/>
        <path d="M123 39 L137 31 M141 39 L155 31 M159 39 L173 31" stroke="#fff3a7" stroke-width="6"/></g>""",
        "audio": """<g transform="rotate(-13 136 89)"><rect x="65" y="47" width="84" height="106" rx="18"/>
        <rect x="73" y="54" width="68" height="91" rx="14" fill="#211836"/>
        <rect x="87" y="28" width="41" height="23" rx="10" fill="url(#metal)"/>
        <circle cx="107" cy="97" r="24" fill="#333148" stroke="#9873fa" stroke-width="4"/><circle cx="108" cy="97" r="8" fill="#fc797e"/>
        <circle cx="90" cy="132" r="4" fill="#6bfccc"/></g>
        <g transform="rotate(10 193 119)"><rect x="149" y="74" width="103" height="94" rx="18"/>
        <rect x="160" y="85" width="80" height="58" rx="9" fill="#14102b"/>
        <path d="M172 116 H181 L185 102 L190 131 L197 95 L202 119 H210 L215 109 L219 116 H229" fill="none" stroke="#c8a9ff" stroke-width="4"/></g>""",
        "light": """<g transform="rotate(18 169 105)">"""
        + "".join(
            f'''<rect x="{x}" y="22" width="31" height="165" rx="13"/><rect x="{x + 3}" y="35" width="25" height="137" rx="6" fill="url(#light)"/><path d="M{x + 11} 44 V161" stroke="#fff" stroke-width="6" />'''
            for x in [118, 171]
        )
        + "</g>",
        "stand": tripod()
        + """<rect x="136" y="47" width="49" height="48" rx="12"/><rect x="120" y="34" width="79" height="16" rx="7"/><path d="M167 65L237 37" stroke-width="9"/><path d="M216 45 L240 35" stroke="#a27bf6" stroke-width="12"/>""",
        "other": """<g transform="rotate(-6 157 100)"><path d="M133 71V49 Q134 37 151 37H186Q197 37 197 49V71" stroke-width="13" fill="none"/>
        <rect x="51" y="58" width="216" height="108" rx="20"/><rect x="62" y="69" width="194" height="83" rx="13" fill="#281e40"/>
        <path d="M71 112H247" stroke="#aa8ddd" stroke-width="5"/><path d="M101 61V162M212 61V162" stroke="#18142b" stroke-width="20"/><rect x="138" y="98" width="39" height="26" rx="6" fill="url(#top)"/></g>""",
    }
    out = Path(__file__).resolve().parents[1] / "web/public/art"
    for name, svg in arts.items():
        (out / f"equipment-{name}.svg").write_text(TEMPLATE.replace("ART", svg))


if __name__ == "__main__":
    draw()
