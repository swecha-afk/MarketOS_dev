/** The drawn ring on black cards. Decorative only. */
const STRANDS = Array.from({ length: 44 }, (_, index) => index)

export function RingArt() {
  return (
    <svg className="ring-art" viewBox="0 0 240 240" aria-hidden="true">
      <defs>
        <linearGradient id="ring-strand" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stopColor="#fff" /><stop offset=".55" stopColor="#8d8d96" /><stop offset="1" stopColor="#26262b" /></linearGradient>
        <radialGradient id="ring-ball" cx=".35" cy=".3" r=".8"><stop offset="0" stopColor="#fff" /><stop offset=".55" stopColor="#c9c9cf" /><stop offset="1" stopColor="#6c6c75" /></radialGradient>
      </defs>
      {STRANDS.map((index) => (
        <ellipse key={index} cx="120" cy="47" rx="50" ry="19" fill="none" stroke="url(#ring-strand)" strokeWidth="1.5" opacity=".75" transform={`rotate(${index * 360 / STRANDS.length} 120 120) rotate(32 120 47)`} />
      ))}
      <circle cx="120" cy="120" r="33" fill="url(#ring-ball)" />
      <circle cx="120" cy="120" r="4" fill="#17171a" />
    </svg>
  )
}
