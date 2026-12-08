from __future__ import annotations

import ast
import math


class SafeFormula:
    """Restricted expression evaluator used by gauge and custom-sensor formulas."""

    ALLOWED_FUNCTIONS = {
        "log10": math.log10,
        "ln": math.log,
        "exp": math.exp,
        "sqrt": math.sqrt,
        "abs": abs,
    }

    ALLOWED_NODES = (
        ast.Expression,
        ast.BinOp,
        ast.UnaryOp,
        ast.Add,
        ast.Sub,
        ast.Mult,
        ast.Div,
        ast.Pow,
        ast.Mod,
        ast.USub,
        ast.UAdd,
        ast.Load,
        ast.Name,
        ast.Constant,
        ast.Call,
    )

    def __init__(self, expression: str) -> None:
        # Accept the visually familiar ^ notation in user-entered formulas.
        self.expression = expression.replace("^", "**")
        self.tree = ast.parse(self.expression, mode="eval")

        for node in ast.walk(self.tree):
            if not isinstance(node, self.ALLOWED_NODES):
                raise ValueError(
                    f"Unsupported formula element: {type(node).__name__}"
                )

            if isinstance(node, ast.Call):
                if not isinstance(node.func, ast.Name):
                    raise ValueError("Only named functions are allowed.")
                if node.func.id not in self.ALLOWED_FUNCTIONS:
                    raise ValueError(
                        f"Function '{node.func.id}' is not allowed."
                    )

    def evaluate(self, variables: dict[str, float]) -> float:
        namespace = dict(self.ALLOWED_FUNCTIONS)
        namespace.update(variables)

        value = eval(
            compile(self.tree, "<sensor formula>", "eval"),
            {"__builtins__": {}},
            namespace,
        )
        return float(value)


def parse_custom_table(text: str) -> list[tuple[float, float]]:
    """Parse a voltage/value calibration table entered by the user."""

    points: list[tuple[float, float]] = []

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue

        normalized = (
            line.replace("->", ",")
            .replace("=", ",")
            .replace(";", ",")
        )
        parts = [part.strip() for part in normalized.split(",") if part.strip()]

        if len(parts) != 2:
            parts = line.split()

        if len(parts) != 2:
            raise ValueError(
                f"Invalid calibration-table line: {raw_line}"
            )

        voltage, value = float(parts[0]), float(parts[1])
        points.append((voltage, value))

    points.sort(key=lambda item: item[0])

    if len(points) < 2:
        raise ValueError("Calibration table needs at least two points.")

    if len({point[0] for point in points}) != len(points):
        raise ValueError(
            "Calibration-table voltages must be unique."
        )

    return points


def interpolate_table(
    points: list[tuple[float, float]],
    voltage: float,
) -> float:
    """Piecewise-linear interpolation with linear extrapolation at both ends."""

    if voltage <= points[0][0]:
        left, right = points[0], points[1]
    elif voltage >= points[-1][0]:
        left, right = points[-2], points[-1]
    else:
        left, right = points[0], points[1]
        for first, second in zip(points, points[1:]):
            if first[0] <= voltage <= second[0]:
                left, right = first, second
                break

    return (
        left[1]
        + (voltage - left[0])
        * (right[1] - left[1])
        / (right[0] - left[0])
    )


def apply_two_point_calibration(
    measured_value: float,
    measured_point_1: float,
    reference_point_1: float,
    measured_point_2: float,
    reference_point_2: float,
) -> float:
    """Map a measured value to a reference scale using two calibration points.

    The two *measured* points are the uncalibrated reconstructed input voltages
    reported by the controller while two known reference voltages are applied.
    The result is linearly interpolated/extrapolated between/from those points.
    """

    values = (
        measured_value,
        measured_point_1,
        reference_point_1,
        measured_point_2,
        reference_point_2,
    )
    if not all(math.isfinite(float(value)) for value in values):
        raise ValueError("Analog calibration values must be finite.")

    span = float(measured_point_2) - float(measured_point_1)
    if abs(span) < 1e-12:
        raise ValueError("Analog calibration measured points must differ.")

    gain = (float(reference_point_2) - float(reference_point_1)) / span
    return float(reference_point_1) + (float(measured_value) - float(measured_point_1)) * gain


def validate_analog_calibration(m1, r1, m2, r2):
    """Validate voltage calibration independently of the UI and config source."""
    values = tuple(float(v) for v in (m1, r1, m2, r2))
    if not all(math.isfinite(v) for v in values):
        raise ValueError("Analog calibration points must be finite.")
    m1, r1, m2, r2 = values
    if not all(0 <= v <= 10 for v in (r1, r2)):
        raise ValueError("Reference voltages must be within 0–10 V.")
    if not all(-0.1 <= v <= 10.2 for v in (m1, m2)):
        raise ValueError("Measured calibration points must be near the 0–10 V input range.")
    if abs(m2 - m1) < 0.1:
        raise ValueError("Use calibration points at least 0.1 V apart.")
    gain = (r2 - r1) / (m2 - m1)
    if not math.isfinite(gain) or gain <= 0:
        raise ValueError("Analog calibration must have a positive finite slope.")
    return gain, r1 - gain * m1
