// Only the hosted iPhone page needs its standalone browser UI removed.
// Keep the stream layers, notices, activation prompt and input handlers intact.
(() => {
  const stage = document.querySelector(".standalone-watch .viewer-stage");
  const phone = stage?.querySelector("#phone");
  const canvas = phone?.querySelector("canvas#screen");
  if (!canvas) return;

  // Match the native canvas in both appearances. Small tiles use the card surface.
  const style = document.createElement("style");
  style.textContent = `
    :root {
      color-scheme: light dark;
      --bm-paper: #f6f7f1; --bm-grid: #eaebe5; --bm-ink: #20231e; --bm-card: #fff;
    }
    @media (prefers-color-scheme: dark) {
      :root {
        --bm-paper: #191c19; --bm-grid: #242824; --bm-ink: #e5e9df; --bm-card: #222621;
      }
    }
    html, body { background: var(--bm-paper); color: var(--bm-ink) }
    .standalone-watch { padding: 0; gap: 0 }
    .standalone-watch-header, .stage-caption, .standalone-watch .viewer-toolbar, .kbd-fab { display: none }
    .standalone-watch .viewer-stage {
      background-color: var(--bm-paper);
      background-image: linear-gradient(to right, var(--bm-grid) .5px, transparent .5px),
                        linear-gradient(to bottom, var(--bm-grid) .5px, transparent .5px);
      background-position: calc(50% + 20px) 0;
      background-size: 40px 40px;
      padding: 0;
    }
    .viewer-stage #phone {
      border: none; outline: none; border-radius: 0; background: transparent;
      width: var(--bm-width) !important; height: var(--bm-height) !important;
    }
    #phone.sideways #screen, #phone.sideways #rtc {
      width: var(--bm-height); height: var(--bm-width);
    }
    .standalone-watch .viewer-notice {
      order: 1; color: var(--bm-ink); padding: 6px 12px; text-align: center;
      font: 12px/1.4 -apple-system, sans-serif;
    }
    @media (max-width: 365px), (max-height: 350px) {
      .standalone-watch .viewer-stage { background: var(--bm-card) }
    }
  `;
  document.head.appendChild(style);

  // The standalone viewer reserves pixels for the header, captions and bezel
  // even when hidden. Fit the actual frame to the remaining area instead.
  const video = phone.querySelector("#rtc");
  function fit() {
    const source = video && !video.hidden && video.videoWidth ? video : canvas;
    let w = source.videoWidth || source.width, h = source.videoHeight || source.height;
    if (phone.classList.contains("sideways")) [w, h] = [h, w];
    if (!w || !h || !stage.clientWidth || !stage.clientHeight) return;
    const scale = Math.min(stage.clientWidth / w, stage.clientHeight / h);
    phone.style.setProperty("--bm-width", w * scale + "px");
    phone.style.setProperty("--bm-height", h * scale + "px");
  }
  new ResizeObserver(fit).observe(stage);
  const changes = new MutationObserver(fit);
  changes.observe(canvas, {attributeFilter: ["width", "height"]});
  changes.observe(phone, {attributeFilter: ["class"]});
  if (video) {
    changes.observe(video, {attributeFilter: ["hidden"]});
    video.addEventListener("resize", fit);
  }
  fit();
})();
