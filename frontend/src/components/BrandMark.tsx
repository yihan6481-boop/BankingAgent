export function BrandMark({ size = 32 }: { size?: number }) {
  return (
    <span
      className="brand-mark-wrap"
      style={{
        display: 'inline-flex',
        alignItems: 'center',
        justifyContent: 'center',
        width: size,
        height: size,
        borderRadius: Math.round(size * 0.28),
        background: 'var(--brand-navy)',
        color: '#FFFFFF',
        flexShrink: 0,
      }}
      aria-hidden="true"
    >
      <svg
        className="brand-mark"
        width={Math.round(size * 0.68)}
        height={Math.round(size * 0.68)}
        viewBox="0 0 36 36"
        fill="none"
        aria-hidden="true"
      >
        <path
          d="M22.5 10.5c-2.6-3.5-8-3.8-11-.7L7.5 14a7 7 0 0 0 10.1 9.5l3.5-3.9"
          stroke="currentColor"
          strokeWidth="3.2"
          strokeLinecap="round"
        />
        <path
          d="M13.5 25.5c2.6 3.5 8 3.8 11 .7l4-4.2a7 7 0 0 0-10.1-9.5l-3.5 3.9"
          stroke="#7CC4FF"
          strokeWidth="3.2"
          strokeLinecap="round"
        />
      </svg>
    </span>
  )
}
