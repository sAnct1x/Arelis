VARYING vec2 vP;
VARYING vec2 vW;
void MAIN() {
  float r = length(vP * vec2(1.0, 1.15));
  float a = exp(-r * r * 4.5) * 0.14 * (1.0 - 0.35 * clamp(uFX.y, 0.0, 1.0));
  FRAGCOLOR = vec4(mix(uA, uB, 0.35) * a, 1.0);
}
