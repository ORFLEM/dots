#version 450
#include "zwwm.glsl"

layout(set = 1, binding = 0, std140) uniform Config {
    int radius;
    int cell_size;
    int edge_width;
    int refraction;
    int dispersion;
    int darkness;
    int grain;
} config;

float hash21(vec2 p) {
    return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453);
}
vec3 frosted(vec2 p, vec2 resolution, float cell) {
    vec2 uv = clamp(p / resolution, vec2(0.0), vec2(1.0));
    vec2 center = (floor(p / cell) + 0.5) * cell;
    vec2 cuv = clamp(center / resolution, vec2(0.0), vec2(1.0));
    return mix(zwwm_blurred_backdrop(uv).rgb,
               zwwm_blurred_backdrop(cuv).rgb, 0.78);
}
void main() {
    vec4 client = vec4(zwwm.color.rgb * zwwm.color.a, zwwm.color.a);
    if ((zwwm.flags & ZWWM_HAS_TEXTURE) != 0u)
        client *= zwwm_window(zwwm_texture_rect_uv());
    if ((zwwm.state & (ZWWM_STATE_POPUP | ZWWM_STATE_FULLSCREEN)) != 0u) {
        zwwm_out = client;
        return;
    }
    vec2 size = max(zwwm.toplevel_rect.zw, vec2(1.0));
    vec2 local = zwwm_position - zwwm.toplevel_rect.xy;
    vec2 q = (local - size * 0.5) / max(size * 0.5, vec2(1.0));
    float r = length(q);
    vec2 direction = q / max(r, 0.0001);
    float d = zwwm_rounded_rect_distance(local, size, float(config.radius));
    float edge = 1.0 - smoothstep(0.0, max(float(config.edge_width), 1.0), max(-d, 0.0));
    float center = exp(-2.2 * r * r);
    // Finite radial lens: no singularity at the center.
    vec2 bend = direction * float(config.refraction) * (0.18 * r * center + edge * edge);
    vec2 p = gl_FragCoord.xy + bend;
    vec2 res = max(zwwm.output_size, vec2(1.0));
    float cell = max(float(config.cell_size), 1.0);
    vec2 axis = normalize(vec2(1.0, 0.36) + direction * 0.25);
    vec2 split = axis * float(config.dispersion) * (0.25 + 0.75 * center + 0.65 * edge);
    vec3 bg = vec3(frosted(p + split, res, cell).r,
                   frosted(p, res, cell).g,
                   frosted(p - split, res, cell).b);
    // A little sharp refraction at the rim, over the cellular blur.
    vec3 prism = vec3(zwwm_backdrop(clamp((p + split) / res, 0.0, 1.0)).r,
                      zwwm_backdrop(clamp(p / res, 0.0, 1.0)).g,
                      zwwm_backdrop(clamp((p - split) / res, 0.0, 1.0)).b);
    bg = mix(bg, prism, edge * 0.48);
    bg *= 1.0 - clamp(float(config.darkness) / 100.0, 0.0, 0.9) * (0.30 + 0.70 * center);
    float noise = (hash21(floor(gl_FragCoord.xy)) - 0.5) * float(config.grain) / 100.0;
    bg = clamp(bg + vec3(noise), 0.0, 1.0);
    // Keep client texture undistorted. Opacity controls glass visibility.
    client *= clamp(zwwm.opacity, 0.0, 1.0);
    vec4 result = client + vec4(bg, 1.0) * (1.0 - client.a);
    float clip = zwwm_rounded_rect_distance(zwwm_position - zwwm.clip_rect.xy,
                                            zwwm.clip_rect.zw, zwwm.clip_radius);
    zwwm_out = result * clamp(0.5 - clip, 0.0, 1.0);
}
