#version 450
#include "zwwm.glsl"
layout(set = 1, binding = 0, std140) uniform Config { int width; int radius; vec4 gradient_colors[20]; int gradient_colors_count; vec4 focused_gradient_colors[20]; int focused_gradient_colors_count; } config;
void main() {
 float outer = clamp(0.5 - zwwm_rounded_rect_distance(zwwm_local, zwwm.draw_rect.zw, zwwm.corner_radius), 0.0, 1.0);
 float inner = clamp(0.5 - zwwm_rounded_rect_distance(zwwm_position - zwwm.texture_rect.xy, zwwm.texture_rect.zw, zwwm.texture_corner_radius), 0.0, 1.0);
 vec4 c = (zwwm.state & ZWWM_STATE_FOCUSED) != 0u ? config.focused_gradient_colors[0] : config.gradient_colors[0];
 zwwm_out = vec4(c.rgb*c.a,c.a)*zwwm.opacity*max(outer-inner,0.0);
}
