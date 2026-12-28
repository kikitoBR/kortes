// The opening screen: the Kortes scissors, what is being started, a bar and its percentage.

// The Kortes scissors drawing themselves and snipping (same mark as the app's loaders).
const SPLASH_LOGO = `<svg viewBox="0 0 200 200" width="112" height="112" role="img" aria-label="Carregando">
  <g class="w">
    <g class="g" stroke="#9D9FA2" stroke-width="16.6" fill="none">
      <circle cx="44.3" cy="61.1" r="25" class="c" />
      <line x1="44.3" y1="86.1" x2="103.5" y2="86.1" class="s" />
      <line x1="150" y1="86.1" x2="180.7" y2="86.1" stroke-linecap="round" class="t" />
    </g>
    <g class="d" stroke="#1D2022" stroke-width="16.6" fill="none">
      <circle cx="77.7" cy="147.3" r="25" class="c" />
      <line x1="60.02" y1="129.62" x2="156.34" y2="33.3" stroke-linecap="round" class="b" />
    </g>
  </g>
</svg>`;

const SPLASH_CSS = `
  .w { transform-origin: 100px 100px; animation: breathe 1.4s ease-in-out infinite; }
  .g, .d { transform-origin: 103.5px 86.1px; }
  .g { animation: cut-g 1.4s cubic-bezier(.45,.05,.55,.95) infinite; }
  .d { animation: cut-d 1.4s cubic-bezier(.45,.05,.55,.95) infinite; }
  .c { stroke-dasharray: 160; animation: tc 1.4s ease-in-out infinite; }
  .s { stroke-dasharray: 65; animation: ts 1.4s ease-in-out infinite; }
  .t { stroke-dasharray: 36; animation: tt 1.4s ease-in-out infinite; }
  .b { stroke-dasharray: 142; animation: tb 1.4s ease-in-out infinite; }
  @keyframes breathe { 0%,100% { transform: scale(.96); opacity: .72 } 35%,72% { transform: scale(1); opacity: 1 } 55% { transform: scale(1.025); opacity: 1 } }
  @keyframes cut-g { 0%,38%,78%,100% { transform: rotate(0) } 56% { transform: rotate(-11deg) } }
  @keyframes cut-d { 0%,38%,78%,100% { transform: rotate(0) } 56% { transform: rotate(11deg) } }
  @keyframes tc { 0% { stroke-dashoffset: 160 } 34%,80% { stroke-dashoffset: 0 } 100% { stroke-dashoffset: -160 } }
  @keyframes ts { 0%,8% { stroke-dashoffset: 65 } 36%,80% { stroke-dashoffset: 0 } 100% { stroke-dashoffset: -65 } }
  @keyframes tt { 0%,14% { stroke-dashoffset: 36 } 38%,80% { stroke-dashoffset: 0 } 100% { stroke-dashoffset: -36 } }
  @keyframes tb { 0%,10% { stroke-dashoffset: 142 } 36%,80% { stroke-dashoffset: 0 } 100% { stroke-dashoffset: -142 } }
  .bar { width: 280px; height: 8px; border-radius: 99px; background: #e7e2da; overflow: hidden }
  .fill { height: 100%; width: 100%; border-radius: 99px; background: #1d2022; transform: scaleX(0); transform-origin: left }
  .row { margin: 20px auto 0; width: 280px; display: flex; justify-content: space-between; gap: 12px; color: #57534e; font-size: 14px }
  #p { font-variant-numeric: tabular-nums; font-weight: 600; color: #1c1917 }
  #n { margin: 16px auto 0; max-width: 340px; min-height: 40px; color: #78716c; font-size: 13px; line-height: 1.5; text-wrap: balance }`;

// Runs in the page. A step starts at `at` percent and may creep towards `until` while it lasts, so the bar never
// looks stuck, never goes back and never claims a step that has not finished.
function bar() {
  const fill = document.getElementById("f");
  const track = document.getElementById("b");
  const number = document.getElementById("p");
  let shown = 0;
  let at = 0;
  let until = 2;
  const draw = () => {
    fill.style.transform = "scaleX(" + shown / 100 + ")";
    number.textContent = Math.floor(shown) + "%";
    track.setAttribute("aria-valuenow", String(Math.floor(shown)));
  };
  window.kortesStep = (step) => {
    at = Math.max(at, step.at);
    until = Math.max(at, step.until);
    if (step.message) document.getElementById("m").textContent = step.message;
    if (step.note) document.getElementById("n").textContent = step.note;
    if (at >= 100) shown = 100;
    draw();
  };
  setInterval(() => {
    shown += shown < at ? Math.max(0.1, (at - shown) * 0.15) : (until - shown) * 0.004;
    shown = Math.min(shown, Math.max(at, until));
    draw();
  }, 50);
}

function splashHtml(message) {
  return `<!doctype html><html lang="pt-BR"><meta charset="utf-8">
    <style>${SPLASH_CSS}</style>
    <body style="margin:0;height:100vh;display:grid;place-items:center;background:#faf8f5;
      font:15px system-ui,sans-serif;color:#1c1917;user-select:none;cursor:default">
      <div style="text-align:center">
        ${SPLASH_LOGO}
        <div style="margin-top:10px;font-size:28px;font-weight:700;letter-spacing:-.02em">Kortes</div>
        <div class="row"><span id="m">${message}</span><span id="p">0%</span></div>
        <div class="bar" id="b" style="margin:8px auto 0" role="progressbar" aria-label="Abrindo o Kortes"
          aria-valuemin="0" aria-valuemax="100" aria-valuenow="0"><div class="fill" id="f"></div></div>
        <div id="n"></div>
      </div><script>(${bar})()</script></body></html>`;
}

module.exports = { splashHtml };
