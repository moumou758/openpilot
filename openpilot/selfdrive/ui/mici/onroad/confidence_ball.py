import numpy as np
import raylib_nb as rl
from openpilot.selfdrive.ui.ui_state import ui_state, UIStatus
from openpilot.selfdrive.ui.mici.onroad.status import StatusFade
from openpilot.system.ui.widgets import Widget
from openpilot.system.ui.lib.application import gui_app
from openpilot.system.ui.lib.polygon import Gradient, draw_polygon
from openpilot.common.filter_simple import FirstOrderFilter

from openpilot.selfdrive.ui.sunnypilot.mici.onroad.confidence_ball import ConfidenceBallSP


CIRCLE_PTS = np.stack([np.cos(t := np.linspace(0, 2 * np.pi, 64, endpoint=False)), np.sin(t)], axis=1)
# drop shadow: offset (0, 2), blur 8, black at 75%. Stacked discs at gaussian quantiles approximate the blur
SHADOW_OFFSET, SHADOW_SIGMA, SHADOW_ALPHA = 2, 4, 0.75
SHADOW_QUANTILES = (-1.53, -0.89, -0.49, -0.16, 0.16, 0.49, 0.89, 1.53)
SHADOW_LAYER_COLOR = rl.Color(0, 0, 0, round(255 * (1 - (1 - SHADOW_ALPHA) ** (1 / len(SHADOW_QUANTILES)))))
BALL_POSITION_RC = 0.5  # match the mici confidence-ball position response


def draw_circle_gradient(center_x: float, center_y: float, radius: float,
                         top: rl.Color, bottom: rl.Color, alpha: float = 1.0) -> None:
  screen = rl.Rectangle(0, 0, gui_app.width, gui_app.height)
  shadow = rl.Color(0, 0, 0, round(SHADOW_LAYER_COLOR.a * alpha))
  for z in SHADOW_QUANTILES:
    draw_polygon(screen, CIRCLE_PTS * (radius + z * SHADOW_SIGMA) + (center_x, center_y + SHADOW_OFFSET), color=shadow)
  top, bottom = rl.Color(top.r, top.g, top.b, round(top.a * alpha)), rl.Color(bottom.r, bottom.g, bottom.b, round(bottom.a * alpha))
  # gradient y is measured from the bottom of the screen
  gradient = Gradient(start=(0, 1 - (center_y - radius) / gui_app.height), end=(0, 1 - (center_y + radius) / gui_app.height),
                      colors=[bottom, top], stops=[0.0, 1.0])
  draw_polygon(screen, CIRCLE_PTS * radius + (center_x, center_y), gradient=gradient)


class ConfidenceBall(Widget, ConfidenceBallSP):
  def __init__(self):
    Widget.__init__(self)
    ConfidenceBallSP.__init__(self)
    self._confidence_filter = FirstOrderFilter(0.0, BALL_POSITION_RC, 1 / gui_app.target_fps)
    self._alpha_filter = FirstOrderFilter(1.0, 0.05, 1 / gui_app.target_fps)
    self._status = StatusFade(0.1)
    self._disengaged_filter = FirstOrderFilter(0.0, BALL_POSITION_RC, 1 / gui_app.target_fps, initialized=False)
    self._disengaged_weight = 0.0
    self._hidden = False

  def set_hidden(self, hidden: bool):
    self._hidden = hidden

  def _update_state(self):
    # rests at the bottom while disengaged
    predictions = ui_state.sm['modelV2'].meta.disengagePredictions
    if ui_state.status in (UIStatus.LAT_ONLY, UIStatus.LONG_ONLY):
      self._confidence_filter.update(1 - max(self.get_animate_status_probs() or [1]))
    else:
      self._confidence_filter.update(ui_state.status != UIStatus.DISENGAGED and
                                     (1 - max(predictions.brakeDisengageProbs or [1])) * (1 - max(predictions.steerOverrideProbs or [1])))

    self._disengaged_weight = self._disengaged_filter.update(1.0 if ui_state.status == UIStatus.DISENGAGED else 0.0)

  def _render(self, _):
    alpha = self._alpha_filter.update(0.0 if self._hidden else 1.0)
    if gui_app.big_ui():
      # Tici/Tizi: triple the Mici radius; keep the ball on the right and map
      # confidence to the middle half of the screen.
      status_dot_radius = 16 * 3
      margin = 40  # twice the previous big-UI right-edge gap (20 px)
      top = self._rect.y + self._rect.height * 0.25
      bottom = self._rect.y + self._rect.height * 0.75
      dot_height = top + (1 - self._confidence_filter.x) * (bottom - top)
      bottom_bar_height = 61 if ui_state.developer_ui in (1, 3) else 0  # bottom / both developer UI modes
      dock_center = self._rect.y + self._rect.height - bottom_bar_height - 20 - status_dot_radius
      dot_height = dot_height * (1 - self._disengaged_weight) + dock_center * self._disengaged_weight
    else:
      status_dot_radius = 16
      margin = 10
      dot_height = (1 - self._confidence_filter.x) * (self._rect.height - 2 * (status_dot_radius + margin)) + status_dot_radius + margin
      dot_height += self._rect.y

    dot_x = self._rect.x + self._rect.width - margin - status_dot_radius
    if gui_app.big_ui() and ui_state.status != UIStatus.DISENGAGED:
      # Persistent rounded-rectangle track behind the confidence ball.
      track_radius = status_dot_radius + 1
      track_rect = rl.Rectangle(dot_x - track_radius, top - track_radius,
                                track_radius * 2, bottom - top + track_radius * 2)
      track_alpha = 0.25 if ui_state.status in (UIStatus.ENGAGED, UIStatus.OVERRIDE, UIStatus.LAT_ONLY) else 0.15
      track_color = rl.Color(255, 255, 255, round(255 * track_alpha))
      rl.draw_rectangle_rounded(track_rect, 1.0, 16, track_color)

    if alpha < 1e-2:
      return

    # confidence zones while engaged, top and bottom gradient colors
    if self._confidence_filter.x > 0.5:
      engaged = (rl.Color(0, 255, 204, 200), rl.Color(0, 255, 0, 200))
    elif self._confidence_filter.x > 0.2:
      engaged = (rl.Color(255, 200, 0, 200), rl.Color(255, 115, 0, 200))
    else:
      engaged = (rl.Color(255, 0, 21, 200), rl.Color(255, 0, 89, 200))
    # Preserve the MADS mode color while MADS reports an override state.
    mads = ui_state.sm['selfdriveStateSP'].mads
    longitudinal_enabled = ui_state.sm['selfdriveState'].enabled
    if mads.available and mads.enabled and not longitudinal_enabled:
      override = (self.MADS_DOT_COLORS[UIStatus.LAT_ONLY],) * 2
    elif mads.available and longitudinal_enabled and not mads.enabled:
      override = (self.MADS_DOT_COLORS[UIStatus.LONG_ONLY],) * 2
    else:
      # Override fades between engaged and disengaged without introducing gray.
      override = engaged
    disengaged = (rl.Color(102, 102, 102, 100), rl.Color(26, 26, 26, 100))
    top_dot_color, bottom_dot_color = (self._status.color({UIStatus.ENGAGED: e, UIStatus.OVERRIDE: o, UIStatus.DISENGAGED: d,
                                                           **self.MADS_DOT_COLORS})
                                       for e, o, d in zip(engaged, override, disengaged, strict=True))

    draw_circle_gradient(dot_x, dot_height, status_dot_radius,
                         top_dot_color, bottom_dot_color, alpha)
