// Decorative, deterministic linework. Never presented as a frame from a lecture.
export function Brand() {
  return (
    <div className="brand">
      <svg width="36" height="36" viewBox="0 0 36 36" aria-hidden="true">
        <rect width="36" height="36" rx="11" fill="#6952dc" />
        <path d="M8 15v6m5-11v16m5-19v22m5-17v12m5-9v6"
          fill="none" stroke="white" strokeWidth="2.6" strokeLinecap="round" />
      </svg>
      <b>VideoMind</b>
    </div>
  )
}

export function Signal({ variant = 0 }: { variant?: number }) {
  return (
    <svg className="signal" viewBox="0 0 480 200" preserveAspectRatio="xMidYMid slice" aria-hidden="true"
      fill="none" stroke="currentColor" strokeWidth="1.2">
      {Array.from({ length: 32 }, (_, i) => (
        <path key={i} opacity={0.36 + i / 60}
          d={variant === 1
            ? `M-20 ${160 - i * 3} Q150 ${-120 + i * 10} 244 98 T500 ${10 + i * 6}`
            : variant === 2
              ? `M-20 ${45 + i * 4} C175 ${220 - i * 9} 240 ${-120 + i * 5} 310 ${62 + i * 4} S420 ${150 - i * 6} 500 ${48 + i * 2}`
              : `M-20 ${90 + i * 4} C140 ${-130 + i * 9} 160 ${255 - i * 4} 250 104 S400 ${-68 + i * 9} 500 ${130 - i * 3}`} />
      ))}
    </svg>
  )
}
