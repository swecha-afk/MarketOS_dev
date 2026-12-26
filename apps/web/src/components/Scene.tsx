/**
 * The lit silver forms behind the glass. The app frame shows a second, blurred copy that is clipped to its
 * outline. It looks like a backdrop blur, but is painted once instead of on every scrolled frame.
 */
export function Scene({ frosted = false }: { frosted?: boolean }) {
  return (
    <div className={frosted ? 'scene frosted' : 'scene'} aria-hidden="true">
      <svg viewBox="0 0 1440 900" preserveAspectRatio="xMidYMid slice">
        <defs>
          <linearGradient id="scene-sky" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stopColor="#f3f3f8" /><stop offset=".5" stopColor="#dedee9" /><stop offset="1" stopColor="#cbc9dd" /></linearGradient>
          <linearGradient id="scene-fold" x1="0" y1="0" x2="1" y2=".7"><stop offset="0" stopColor="#fff" /><stop offset=".45" stopColor="#d4d2e4" /><stop offset="1" stopColor="#a7a2cb" /></linearGradient>
          <linearGradient id="scene-violet" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stopColor="#b9aefc" /><stop offset="1" stopColor="#6a57e8" /></linearGradient>
          <radialGradient id="scene-ball" cx=".34" cy=".28" r=".85"><stop offset="0" stopColor="#fff" /><stop offset=".45" stopColor="#d9d8e6" /><stop offset="1" stopColor="#8f8bb0" /></radialGradient>
          <radialGradient id="scene-glow"><stop offset="0" stopColor="#8f7dfa" stopOpacity=".62" /><stop offset="1" stopColor="#8f7dfa" stopOpacity="0" /></radialGradient>
          <linearGradient id="scene-ring" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stopColor="#fff" /><stop offset=".5" stopColor="#c6c3dc" /><stop offset="1" stopColor="#8580ab" /></linearGradient>
        </defs>
        <g className="forms">
        <rect x="-80" y="-80" width="1600" height="1060" fill="url(#scene-sky)" />
        <circle cx="1080" cy="300" r="520" fill="url(#scene-glow)" />
        <circle cx="260" cy="820" r="420" fill="url(#scene-glow)" />
        <path d="M640-40C760 150 910 60 1040 170S1270 420 1480 330V-40Z" fill="url(#scene-fold)" />
        <path d="M820-40C910 90 1040 40 1150 130S1330 290 1480 210V-40Z" fill="url(#scene-fold)" opacity=".85" />
        <path d="M1010-40C1080 40 1180 20 1260 80S1390 160 1480 110V-40Z" fill="url(#scene-violet)" opacity=".8" />
        <circle cx="190" cy="70" r="150" fill="url(#scene-ball)" />
        <path d="M-40 700C120 620 230 730 380 760S640 840 700 940H-40Z" fill="url(#scene-violet)" opacity=".72" />
        <path d="M-40 790C110 720 240 800 360 830S540 890 570 940H-40Z" fill="url(#scene-fold)" />
        <g transform="rotate(-24 1200 770)"><ellipse cx="1206" cy="784" rx="190" ry="118" fill="none" stroke="#6f69a0" strokeOpacity=".35" strokeWidth="74" /><ellipse cx="1200" cy="770" rx="190" ry="118" fill="none" stroke="url(#scene-ring)" strokeWidth="70" /><ellipse cx="1192" cy="757" rx="196" ry="122" fill="none" stroke="#fff" strokeOpacity=".7" strokeWidth="7" /></g>
        </g>
      </svg>
    </div>
  )
}
