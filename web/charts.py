from decimal import Decimal, ROUND_HALF_UP

from web.templatetags.money import eur

ZERO = Decimal("0.00")
COORD_QUANTUM = Decimal("0.1")


def _fmt_coord(value):
    return str(value.quantize(COORD_QUANTUM, rounding=ROUND_HALF_UP))


def _nice_ceiling(max_value):
    if max_value <= ZERO:
        return Decimal("100.00")
    exponent = 0
    scaled = max_value
    while scaled >= Decimal("10"):
        scaled /= Decimal("10")
        exponent += 1
    while scaled < Decimal("1"):
        scaled *= Decimal("10")
        exponent -= 1
    magnitude = Decimal(10) ** exponent
    if scaled <= Decimal("1"):
        step = Decimal("1")
    elif scaled <= Decimal("2"):
        step = Decimal("2")
    elif scaled <= Decimal("2.5"):
        step = Decimal("2.5")
    elif scaled <= Decimal("5"):
        step = Decimal("5")
    else:
        step = Decimal("10")
    ceiling = step * magnitude
    if ceiling < max_value:
        ceiling = Decimal("10") * magnitude
    return ceiling.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _format_axis_eur(value):
    # Compact EUR label for axis ticks (no trailing ,00 when whole euro).
    quantized = value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if quantized == quantized.to_integral_value():
        sign = "-" if quantized < ZERO else ""
        integer_str = f"{abs(int(quantized))}"
        grouped = []
        while len(integer_str) > 3:
            grouped.append(integer_str[-3:])
            integer_str = integer_str[:-3]
        grouped.append(integer_str)
        return f"{sign}{'.'.join(reversed(grouped))}€"
    return eur(quantized)


def _compute_signed_range(values):
    if not values:
        return Decimal("0.00"), Decimal("100.00"), False

    raw_min = min(values)
    raw_max = max(values)
    has_data = any(v != ZERO for v in values)

    if raw_min >= ZERO and raw_max >= ZERO:
        low = ZERO
        high = _nice_ceiling(raw_max)
    elif raw_min <= ZERO and raw_max <= ZERO:
        low = -_nice_ceiling(abs(raw_min))
        high = ZERO
    else:
        abs_span = max(abs(raw_min), abs(raw_max))
        nice_abs = _nice_ceiling(abs_span)
        low = -nice_abs
        high = nice_abs

    if high == low:
        high = low + Decimal("100.00")
    return low, high, has_data


def _scale_y(value, *, min_val, max_val, top, plot_height):
    span = max_val - min_val
    if span <= ZERO:
        return top + plot_height
    ratio = (value - min_val) / span
    return top + plot_height - (ratio * plot_height)


def build_cashflow_chart(months_series):
    width = Decimal("640")
    height = Decimal("240")
    pad_left = Decimal("68")
    pad_right = Decimal("16")
    pad_top = Decimal("18")
    pad_bottom = Decimal("36")
    plot_width = width - pad_left - pad_right
    plot_height = height - pad_top - pad_bottom
    baseline_y = pad_top + plot_height

    values = []
    for item in months_series:
        values.append(item["external_income"])
        values.append(item["external_spending"])

    has_data = any(v > ZERO for v in values)
    max_raw = max(values) if values else ZERO
    max_val = _nice_ceiling(max_raw)

    y_ticks = []
    tick_steps = 4
    for i in range(tick_steps + 1):
        tick_value = (max_val * Decimal(i)) / Decimal(tick_steps)
        tick_y = _scale_y(
            tick_value,
            min_val=ZERO,
            max_val=max_val,
            top=pad_top,
            plot_height=plot_height,
        )
        y_ticks.append(
            {
                "value": tick_value,
                "label": _format_axis_eur(tick_value),
                "y": _fmt_coord(tick_y),
            }
        )

    count = len(months_series)
    groups = []
    if count > 0:
        slot_width = plot_width / Decimal(count)
        inner_gap = min(Decimal("4"), slot_width * Decimal("0.08"))
        max_bar_width = Decimal("26")
        bar_width = min(
            max_bar_width,
            max(Decimal("4"), (slot_width * Decimal("0.68") - inner_gap) / Decimal("2")),
        )
        pair_width = (bar_width * Decimal("2")) + inner_gap
        label_step = 1 if count <= 8 else 2

        for idx, item in enumerate(months_series):
            slot_left = pad_left + (slot_width * Decimal(idx))
            pair_left = slot_left + ((slot_width - pair_width) / Decimal("2"))
            center_x = slot_left + (slot_width / Decimal("2"))

            income_val = item["external_income"]
            spending_val = item["external_spending"]

            inc_y = _scale_y(
                income_val,
                min_val=ZERO,
                max_val=max_val,
                top=pad_top,
                plot_height=plot_height,
            )
            inc_h = baseline_y - inc_y
            if income_val > ZERO and inc_h < Decimal("2"):
                inc_h = Decimal("2")
                inc_y = baseline_y - inc_h

            spd_y = _scale_y(
                spending_val,
                min_val=ZERO,
                max_val=max_val,
                top=pad_top,
                plot_height=plot_height,
            )
            spd_h = baseline_y - spd_y
            if spending_val > ZERO and spd_h < Decimal("2"):
                spd_h = Decimal("2")
                spd_y = baseline_y - spd_h

            show_label = (idx % label_step == 0) or (idx == count - 1)
            groups.append(
                {
                    "month_str": item["month_str"],
                    "label": item["short_label"],
                    "full_label": item.get("label", item["short_label"]),
                    "show_label": show_label,
                    "label_x": _fmt_coord(center_x),
                    "income_bar": {
                        "x": _fmt_coord(pair_left),
                        "y": _fmt_coord(inc_y),
                        "width": _fmt_coord(bar_width),
                        "height": _fmt_coord(max(ZERO, inc_h)),
                        "value": income_val,
                        "formatted": eur(income_val),
                    },
                    "spending_bar": {
                        "x": _fmt_coord(pair_left + bar_width + inner_gap),
                        "y": _fmt_coord(spd_y),
                        "width": _fmt_coord(bar_width),
                        "height": _fmt_coord(max(ZERO, spd_h)),
                        "value": spending_val,
                        "formatted": eur(spending_val),
                    },
                    "net_formatted": eur(item["net_savings"]),
                }
            )

    return {
        "view_box": f"0 0 {int(width)} {int(height)}",
        "width": int(width),
        "height": int(height),
        "plot_left": _fmt_coord(pad_left),
        "plot_right": _fmt_coord(width - pad_right),
        "baseline_y": _fmt_coord(baseline_y),
        "label_y": _fmt_coord(height - Decimal("14")),
        "y_ticks": y_ticks,
        "groups": groups,
        "has_data": has_data,
    }


def build_bucket_spending_chart(months_series, *, average_spending):
    width = Decimal("560")
    height = Decimal("200")
    pad_left = Decimal("64")
    pad_right = Decimal("16")
    pad_top = Decimal("18")
    pad_bottom = Decimal("34")
    plot_width = width - pad_left - pad_right
    plot_height = height - pad_top - pad_bottom
    baseline_y = pad_top + plot_height

    values = [item["external_spending"] for item in months_series]
    if average_spending is not None and average_spending > ZERO:
        values.append(average_spending)

    has_data = any(item["external_spending"] > ZERO for item in months_series)
    max_raw = max(values) if values else ZERO
    max_val = _nice_ceiling(max_raw)

    y_ticks = []
    for i in range(4):
        tick_value = (max_val * Decimal(i)) / Decimal(3)
        tick_y = _scale_y(
            tick_value,
            min_val=ZERO,
            max_val=max_val,
            top=pad_top,
            plot_height=plot_height,
        )
        y_ticks.append(
            {
                "value": tick_value,
                "label": _format_axis_eur(tick_value),
                "y": _fmt_coord(tick_y),
            }
        )

    avg_line_y = None
    avg_formatted = None
    if average_spending is not None and average_spending > ZERO:
        avg_line_y = _fmt_coord(
            _scale_y(
                average_spending,
                min_val=ZERO,
                max_val=max_val,
                top=pad_top,
                plot_height=plot_height,
            )
        )
        avg_formatted = eur(average_spending)

    count = len(months_series)
    bars = []
    if count > 0:
        slot_width = plot_width / Decimal(count)
        bar_width = min(Decimal("34"), max(Decimal("8"), slot_width * Decimal("0.56")))
        label_step = 1 if count <= 8 else 2
        for idx, item in enumerate(months_series):
            slot_left = pad_left + (slot_width * Decimal(idx))
            center_x = slot_left + (slot_width / Decimal("2"))
            bar_x = center_x - (bar_width / Decimal("2"))
            val = item["external_spending"]
            bar_y = _scale_y(
                val,
                min_val=ZERO,
                max_val=max_val,
                top=pad_top,
                plot_height=plot_height,
            )
            bar_h = baseline_y - bar_y
            if val > ZERO and bar_h < Decimal("2"):
                bar_h = Decimal("2")
                bar_y = baseline_y - bar_h
            show_label = (idx % label_step == 0) or (idx == count - 1)
            bars.append(
                {
                    "label": item["short_label"],
                    "full_label": item.get("label", item["short_label"]),
                    "show_label": show_label,
                    "label_x": _fmt_coord(center_x),
                    "x": _fmt_coord(bar_x),
                    "y": _fmt_coord(bar_y),
                    "width": _fmt_coord(bar_width),
                    "height": _fmt_coord(max(ZERO, bar_h)),
                    "value": val,
                    "formatted": eur(val),
                }
            )

    return {
        "view_box": f"0 0 {int(width)} {int(height)}",
        "width": int(width),
        "height": int(height),
        "plot_left": _fmt_coord(pad_left),
        "plot_right": _fmt_coord(width - pad_right),
        "baseline_y": _fmt_coord(baseline_y),
        "label_y": _fmt_coord(height - Decimal("12")),
        "y_ticks": y_ticks,
        "bars": bars,
        "average_line_y": avg_line_y,
        "average_formatted": avg_formatted,
        "has_data": has_data,
    }


def build_bucket_balance_chart(months_series):
    width = Decimal("560")
    height = Decimal("200")
    pad_left = Decimal("64")
    pad_right = Decimal("18")
    pad_top = Decimal("18")
    pad_bottom = Decimal("34")
    plot_width = width - pad_left - pad_right
    plot_height = height - pad_top - pad_bottom

    values = [item["closing_balance"] for item in months_series]
    min_val, max_val, has_data = _compute_signed_range(values)
    has_negative = any(v < ZERO for v in values)

    y_ticks = []
    for i in range(4):
        tick_value = min_val + ((max_val - min_val) * Decimal(i)) / Decimal(3)
        tick_y = _scale_y(
            tick_value,
            min_val=min_val,
            max_val=max_val,
            top=pad_top,
            plot_height=plot_height,
        )
        y_ticks.append(
            {
                "value": tick_value,
                "label": _format_axis_eur(tick_value),
                "y": _fmt_coord(tick_y),
            }
        )

    zero_line_y = None
    if min_val <= ZERO <= max_val:
        zero_line_y = _fmt_coord(
            _scale_y(
                ZERO,
                min_val=min_val,
                max_val=max_val,
                top=pad_top,
                plot_height=plot_height,
            )
        )

    count = len(months_series)
    points = []
    polyline_parts = []
    if count > 0:
        label_step = 1 if count <= 8 else 2
        for idx, item in enumerate(months_series):
            if count == 1:
                cx = pad_left + (plot_width / Decimal("2"))
            else:
                cx = pad_left + (plot_width * Decimal(idx)) / Decimal(count - 1)
            val = item["closing_balance"]
            cy = _scale_y(
                val,
                min_val=min_val,
                max_val=max_val,
                top=pad_top,
                plot_height=plot_height,
            )
            cx_s = _fmt_coord(cx)
            cy_s = _fmt_coord(cy)
            polyline_parts.append(f"{cx_s},{cy_s}")
            show_label = (idx % label_step == 0) or (idx == count - 1)
            points.append(
                {
                    "label": item["short_label"],
                    "full_label": item.get("label", item["short_label"]),
                    "show_label": show_label,
                    "cx": cx_s,
                    "cy": cy_s,
                    "value": val,
                    "formatted": eur(val),
                    "is_negative": val < ZERO,
                }
            )

    return {
        "view_box": f"0 0 {int(width)} {int(height)}",
        "width": int(width),
        "height": int(height),
        "plot_left": _fmt_coord(pad_left),
        "plot_right": _fmt_coord(width - pad_right),
        "baseline_y": _fmt_coord(pad_top + plot_height),
        "zero_line_y": zero_line_y,
        "label_y": _fmt_coord(height - Decimal("12")),
        "y_ticks": y_ticks,
        "points": points,
        "polyline_points": " ".join(polyline_parts),
        "has_negative": has_negative,
        "has_data": has_data,
    }
