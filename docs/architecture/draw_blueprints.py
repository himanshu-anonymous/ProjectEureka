"""Draw the architecture blueprints. Edit the facts in sheets.py, then run: python docs/architecture/draw_blueprints.py"""

import textwrap
from html import escape
from pathlib import Path

from sheets import AS_OF, SHEETS

WIDTH, HEIGHT = 1760, 1120
LEFT, TOP, BOTTOM = 50, 190, 838
LINE, FAINT, PAPER, GRID = "#EAF4FF", "#9CC3EA", "#0A2A55", "#12386C"
STATES = {"live": ("#6BF2A8", "LIVE"), "ready": ("#7FD4FF", "READY"), "sample": ("#FFC857", "SAMPLE"), "off": ("#FF7B72", "NOT WORKING")}
FONT = "Consolas, 'DejaVu Sans Mono', Menlo, monospace"


def text(x, y, value, size=13, color=LINE, weight="normal", anchor="start", spacing=0):
    return (
        f'<text x="{x:.0f}" y="{y:.0f}" font-size="{size}" fill="{color}" font-weight="{weight}" '
        f'text-anchor="{anchor}" letter-spacing="{spacing}">{escape(value)}</text>'
    )


def wrap(value, width, size):
    """Lines that fit the width. A long name breaks only after a slash or an underscore."""
    limit, lines = int(width / (size * 0.56)), []
    for line in textwrap.wrap(value, limit, break_long_words=False):
        while len(line) > limit:
            cut = max(line.rfind("/", 1, limit), line.rfind("_", 1, limit), line.rfind(" ", 1, limit)) + 1
            if cut < 2:
                raise SystemExit(f"no place to break: {line}")
            lines.append(line[:cut].rstrip())
            line = line[cut:]
        lines.append(line)
    return lines


def box_lines(part, width):
    title = wrap(part[1], width - 70, 15)
    return title, [line for detail in part[2] for line in wrap(detail, width - 26, 12.5)]


def draw_part(part, x, y, width, height, number):
    color = STATES[part[3]][0] if len(part) > 3 else None
    title, details = box_lines(part, width)
    out = [
        f'<rect x="{x}" y="{y:.0f}" width="{width}" height="{height:.0f}" fill="#0D3264" stroke="{LINE}" stroke-width="1.6"/>',
        f'<path d="M{x + 5} {y + 16:.0f}V{y + 5:.0f}H{x + 16}M{x + width - 16} {y + height - 5:.0f}H{x + width - 5}V{y + height - 16:.0f}" fill="none" stroke="{FAINT}"/>',
        f'<circle cx="{x + 23}" cy="{y + 25:.0f}" r="12" fill="{PAPER}" stroke="{LINE}" stroke-width="1.3"/>',
        text(x + 23, y + 29.5, str(number), 12, anchor="middle", weight="bold"),
    ]
    if color:
        out.append(f'<circle cx="{x + width - 15}" cy="{y + 18:.0f}" r="5.5" fill="{color}"/>')
    cursor = y + 30
    for line in title:
        out.append(text(x + 43, cursor, line, 15, weight="bold"))
        cursor += 18
    cursor += 4
    for line in details:
        out.append(text(x + 14, cursor, line, 12.5, FAINT))
        cursor += 16
    return out


def draw_sheet(index, sheet):
    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {HEIGHT}" width="{WIDTH}" height="{HEIGHT}" font-family="{FONT}" role="img" aria-label="{escape(sheet["title"])}">',
        "<defs>",
        f'<pattern id="s" width="20" height="20" patternUnits="userSpaceOnUse"><path d="M20 0H0V20" fill="none" stroke="{GRID}" stroke-width=".6"/></pattern>',
        f'<pattern id="g" width="100" height="100" patternUnits="userSpaceOnUse"><rect width="100" height="100" fill="url(#s)"/><path d="M100 0H0V100" fill="none" stroke="#1B4A87" stroke-width="1"/></pattern>',
        f'<marker id="a" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="8" markerHeight="8" orient="auto-start-reverse"><path d="M0 0L10 5L0 10z" fill="{LINE}"/></marker>',
        "</defs>",
        f'<rect width="{WIDTH}" height="{HEIGHT}" fill="{PAPER}"/><rect width="{WIDTH}" height="{HEIGHT}" fill="url(#g)"/>',
        f'<rect x="18" y="18" width="{WIDTH - 36}" height="{HEIGHT - 36}" fill="none" stroke="{LINE}" stroke-width="2.4"/>',
        f'<rect x="26" y="26" width="{WIDTH - 52}" height="{HEIGHT - 52}" fill="none" stroke="{FAINT}" stroke-width=".8"/>',
        text(LEFT, 76, sheet["title"].upper(), 30, weight="bold", spacing=2),
        text(LEFT, 106, sheet["purpose"], 16, FAINT),
    ]
    legend = WIDTH - 520
    for color, label in STATES.values():
        out += [f'<circle cx="{legend}" cy="70" r="6" fill="{color}"/>', text(legend + 12, 75, label, 13)]
        legend += 44 + len(label) * 8.6

    columns = sheet["columns"]
    gap = 62
    width = (WIDTH - 2 * LEFT - gap * (len(columns) - 1)) // len(columns)
    placed, number = {}, 0
    for position, (heading, parts) in enumerate(columns):
        x = LEFT + position * (width + gap)
        out += [
            text(x, 160, heading.upper(), 14, weight="bold", spacing=1.5),
            f'<path d="M{x} 170H{x + width}M{x} 165V175M{x + width} 165V175" stroke="{FAINT}" fill="none"/>',
        ]
        heights = []
        for part in parts:
            title, details = box_lines(part, width)
            heights.append(30 + 18 * len(title) + 16 * len(details))
        free = BOTTOM - TOP - sum(heights)
        if free < 14 * (len(parts) - 1):
            raise SystemExit(f'{sheet["file"]}: column "{heading}" is {14 * (len(parts) - 1) - free:.0f}px too tall')
        space = min(84, free / max(1, len(parts) - 1)) if len(parts) > 1 else 0
        y = TOP + (BOTTOM - TOP - sum(heights) - space * (len(parts) - 1)) / 2
        for part, height in zip(parts, heights):
            number += 1
            placed[part[0]] = (position, x, y, width, height, number, part)
            y += height + space

    exits, entries = {}, {}
    for start, end in sheet["flow"]:
        if placed[start][0] != placed[end][0]:
            exits.setdefault(start, []).append(end)
            entries.setdefault(end, []).append(start)
    for table in (exits, entries):
        for key in table:
            table[key].sort(key=lambda other: placed[other][2])
    lanes = {}
    for start, end in sheet["flow"]:
        a, b = placed[start], placed[end]
        if a[0] == b[0]:
            if abs(a[5] - b[5]) != 1:
                raise SystemExit(f'{sheet["file"]}: {start} -> {end} would run behind another part')
            upper, lower = (a, b) if a[2] < b[2] else (b, a)
            x = a[1] + a[3] / 2
            ends = (upper[2] + upper[4], lower[2]) if upper is a else (lower[2], upper[2] + upper[4])
            out.append(f'<path d="M{x:.0f} {ends[0]:.0f}V{ends[1]:.0f}" stroke="{LINE}" stroke-width="1.6" fill="none" marker-end="url(#a)"/>')
            continue
        if b[0] != a[0] + 1:
            raise SystemExit(f'{sheet["file"]}: {start} -> {end} must join neighbouring columns')
        y1 = a[2] + a[4] * (exits[start].index(end) + 1) / (len(exits[start]) + 1)
        y2 = b[2] + b[4] * (entries[end].index(start) + 1) / (len(entries[end]) + 1)
        lanes[a[0]] = lanes.get(a[0], -1) + 1
        middle = a[1] + a[3] + 10 + (lanes[a[0]] * 9) % (gap - 26)
        out.append(
            f'<path d="M{a[1] + a[3]} {y1:.0f}H{middle:.0f}V{y2:.0f}H{b[1] - 1}" stroke="{LINE}" stroke-width="1.6" fill="none" marker-end="url(#a)"/>'
        )
    for position, x, y, part_width, height, part_number, part in placed.values():
        out += draw_part(part, x, y, part_width, height, part_number)

    # Notes on the left, title block on the right.
    out.append(f'<path d="M26 868H{WIDTH - 26}M{WIDTH - 420} 868V{HEIGHT - 26}" stroke="{LINE}" stroke-width="1.4"/>')
    notes = sheet["notes"]
    note_width = (WIDTH - 420 - LEFT) // len(notes)
    for position, (heading, lines) in enumerate(notes):
        x = LEFT + position * note_width
        out.append(text(x, 896, heading.upper(), 13, weight="bold", spacing=1.2))
        y = 918
        for line in lines:
            for part, row in enumerate(wrap(line, note_width - 40, 12.5)):
                out.append(text(x, y, ("- " if part == 0 else "  ") + row, 12.5, FAINT))
                y += 16.5
        if y > HEIGHT - 34:
            raise SystemExit(f'{sheet["file"]}: note "{heading}" is too long')
    x = WIDTH - 402
    color, label = STATES[sheet["state"]]
    out += [
        text(x, 898, "PROJECT EUREKA", 19, weight="bold", spacing=2), text(x, 918, "DGIPR Maha-Command Center", 13, FAINT),
        f'<path d="M{WIDTH - 420} 932H{WIDTH - 26}M{WIDTH - 420} 1012H{WIDTH - 26}M{WIDTH - 220} 1012V{HEIGHT - 26}" stroke="{FAINT}"/>',
        text(x, 954, "STATE", 11, FAINT),
        f'<rect x="{x}" y="964" width="{len(label) * 12 + 30}" height="34" fill="none" stroke="{color}" stroke-width="2.4"/>',
        text(x + 15, 987, label, 18, color, "bold", spacing=1.5),
        text(x, 1034, "SHEET", 11, FAINT), text(x, 1068, f"{index:02d} / {len(SHEETS):02d}", 24, weight="bold"),
        text(WIDTH - 206, 1034, "CHECKED", 11, FAINT), text(WIDTH - 206, 1064, sheet.get("as_of", AS_OF), 17, weight="bold"),
        "</svg>",
    ]
    return "\n".join(out) + "\n"


def main():
    folder = Path(__file__).parent / "blueprints"
    folder.mkdir(exist_ok=True)
    for index, sheet in enumerate(SHEETS, start=1):
        (folder / f"{index:02d}-{sheet['file']}.svg").write_text(draw_sheet(index, sheet), encoding="utf-8", newline="\n")
    print(len(SHEETS), "sheets drawn")


if __name__ == "__main__":
    main()
