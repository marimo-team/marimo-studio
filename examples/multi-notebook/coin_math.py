from math import comb

FLIPS = 10


def head_probabilities(p: float) -> tuple[float, ...]:
    return tuple(
        comb(FLIPS, k) * p**k * (1 - p) ** (FLIPS - k) for k in range(FLIPS + 1)
    )


def probability_chart_svg(probabilities: tuple[float, ...], color: str) -> str:
    left, right = 45, 405
    top, bottom = 14, 137
    column = (right - left) / len(probabilities)
    bar_width = column * 0.66

    def y_at(percent: float) -> float:
        return bottom - percent / 40 * (bottom - top)

    grid = []
    for percent in range(0, 41, 10):
        y = y_at(percent)
        grid.append(f"""
          <line x1="{left}" y1="{y}" x2="{right}" y2="{y}" stroke="#c7cbbe"/>
          <text x="{left - 7}" y="{y + 4}" text-anchor="end">{percent}%</text>
        """)

    bars = []
    for heads, chance in enumerate(probabilities):
        x = left + (heads + 0.5) * column
        y = y_at(chance * 100)
        bars.append(f"""
          <rect x="{x - bar_width / 2:.2f}" y="{y:.2f}" width="{bar_width:.2f}"
            height="{bottom - y:.2f}" rx="1" fill="{color}">
            <title>{heads} heads: {chance:.2%}</title>
          </rect>
          <text x="{x:.2f}" y="{bottom + 18}" text-anchor="middle">{heads}</text>
        """)

    description = ", ".join(
        f"{heads}: {chance:.2%}" for heads, chance in enumerate(probabilities)
    )
    return f"""
    <svg viewBox="0 0 418 186" role="img" aria-label="Chance of each head count: {description}"
      style="display:block;width:100%;height:auto" xmlns="http://www.w3.org/2000/svg">
      <g font-family="system-ui, sans-serif" font-size="14" fill="#4a5449">
        {"".join(grid)}
        {"".join(bars)}
        <text x="{(left + right) / 2}" y="180" text-anchor="middle">Heads in {FLIPS} flips</text>
      </g>
    </svg>
    """
