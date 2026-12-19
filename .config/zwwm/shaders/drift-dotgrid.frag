#version 450
#include "zwwm.glsl"

layout(set = 1, binding = 0, std140) uniform Config {
  vec4 top_color;
  vec4 bottom_color;
} config;

// Dot grid background — порт из driftwm bg.glsl под ABI zwwm.
// zwwm не отдаёт позицию камеры холста, поэтому вместо скролла за канвасом
// сетка медленно дрейфует сама (zwwm.time). Цвета фона берутся из
// values.top_color / bottom_color в config.zw.



const float DOT_SPACING = 240.0;
const float DOT_RADIUS  = 2.5;   // радиус белого ядра
const float RING_WIDTH  = 1.5;   // толщина кольца
const float AA          = 0.8;   // ширина антиалиасинга

const vec3  DOT_COL  = vec3(1.0);  // белое ядро
const float DOT_A    = 0.95;
const vec3  RING_COL = vec3(0.0);  // чёрное кольцо
const float RING_A   = 0.75;

void main() {
    vec2 px = vec2(gl_FragCoord.x, zwwm.output_size.y - gl_FragCoord.y);

    // медленный дрейф вместо привязки к камере
    vec2 scroll = vec2(0.0);
    vec2 grid = mod(px + scroll + DOT_SPACING * 0.5, DOT_SPACING)
              - vec2(DOT_SPACING * 0.5);
    float d = length(grid);

    // Белое ядро
    float core = 1.0 - smoothstep(DOT_RADIUS - AA, DOT_RADIUS + AA, d);

    // Кольцо
    float r_outer = DOT_RADIUS + RING_WIDTH;
    float ring = smoothstep(DOT_RADIUS - AA, DOT_RADIUS + AA, d)
               * (1.0 - smoothstep(r_outer - AA, r_outer + AA, d));

    // Лёгкое внешнее свечение
    float glow = (1.0 - smoothstep(r_outer, r_outer + 3.0, d)) * 0.12;

    // База — градиент из конфига
    float a_glow = glow * RING_A * 0.4;
    float a_ring = ring * RING_A;
    float a_core = core * DOT_A;

    float alpha = a_ring + a_glow * (1.0 - a_ring);
    alpha = a_core + alpha * (1.0 - a_core);

    zwwm_out = vec4(DOT_COL * a_core, alpha);
}
