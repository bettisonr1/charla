const WIDTH = 80
const HEIGHT = 24
const PAD = 2

/** Path segments for runs of consecutive non-null values; a null breaks the line. */
function runs(values: (number | null)[]): { x: number; y: number }[][] {
  const max = Math.max(0, ...values.filter((v): v is number => v !== null))
  const step = values.length > 1 ? (WIDTH - 2 * PAD) / (values.length - 1) : 0
  const out: { x: number; y: number }[][] = []
  let current: { x: number; y: number }[] = []
  values.forEach((v, i) => {
    if (v === null) {
      if (current.length) out.push(current)
      current = []
      return
    }
    const y = max === 0 ? HEIGHT - PAD : HEIGHT - PAD - (v / max) * (HEIGHT - 2 * PAD)
    current.push({ x: PAD + i * step, y })
  })
  if (current.length) out.push(current)
  return out
}

/** A tiny axis-free trend line. Gaps (null) break the line; a lone point is drawn as a dot. */
export default function Sparkline({
  values,
  label,
}: {
  values: (number | null)[]
  label: string
}) {
  return (
    <svg
      className="sparkline"
      viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
      width={WIDTH}
      height={HEIGHT}
      role="img"
      aria-label={label}
    >
      {runs(values).map((run, i) =>
        run.length === 1 ? (
          <circle key={i} cx={run[0].x} cy={run[0].y} r={1.8} />
        ) : (
          <polyline key={i} points={run.map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(' ')} />
        ),
      )}
    </svg>
  )
}
