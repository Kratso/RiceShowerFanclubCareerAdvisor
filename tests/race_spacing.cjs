// Run with node tests/race_spacing.cjs. Check entire paths, including crossings
// between samples, without a live game, personal captures or browser dependency.
const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const {join} = require("node:path");
const vm = require("node:vm");
const page = readFileSync(join(__dirname, "../web/races.html"), "utf8");
const source = page.slice(page.indexOf("function packRanges("), page.indexOf("let lastPackTime"));
const {packRanges, packPaths} = vm.runInNewContext(source + "\n({packRanges,packPaths})");

for (const n of [9, 12, 18, 32]) {
  const runners = Array.from({length:n}, (_, i) => ({rank:i+1, finish:30+i/10}));
  const frames = Array.from({length:121}, (_, k) => {
    const t = k/4;
    return [t, ...runners.map((_, i) => [20*t + 8*Math.sin(t*.7+i)*Math.sin(t*.4)])];
  });
  for (const width of [210, 350, 1120]) {
    const {xs, ys, heights, dt, steps} = packPaths({frames, runners, spans:packRanges(frames)},width);
    for (let k=1; k<=steps; k++) {
      for (let i=0; i<n; i++) {
        assert.ok(Math.abs(ys[k][i]) + 19 <= heights[k]/2);
        assert.ok(Math.abs(ys[k][i]-ys[k-1][i]) <= dt*64 + 1e-6);
        for (let j=0; j<i; j++) {
          // Closest approach along a linearly interpolated segment.
          const x = xs[k-1][i]-xs[k-1][j], y = ys[k-1][i]-ys[k-1][j];
          const dx = xs[k][i]-xs[k][j]-x, dy = ys[k][i]-ys[k][j]-y;
          const f = Math.max(0, Math.min(1, -(x*dx+y*dy)/(dx*dx+dy*dy || 1)));
          assert.ok(Math.hypot(x+f*dx, y+f*dy) >= 36-1e-6);
        }
      }
    }
  }
}
console.log("Gate starts, passing and regrouping passed at all field sizes and widths.");
