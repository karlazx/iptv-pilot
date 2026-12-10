"use strict";

(() => {
  document.querySelectorAll("[data-copy-target]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const target = document.getElementById(btn.dataset.copyTarget);
      if (!target) return;
      const original = btn.textContent;
      try {
        await navigator.clipboard.writeText(target.textContent.trim());
        btn.textContent = btn.dataset.copiedLabel || "Copied!";
        setTimeout(() => {
          btn.textContent = original;
        }, 1600);
      } catch {
        btn.textContent = "Copy failed";
        setTimeout(() => {
          btn.textContent = original;
        }, 1600);
      }
    });
  });

  const lightbox = document.getElementById("lightbox");
  const lightboxImg = document.getElementById("lightbox-img");
  if (lightbox && lightboxImg) {
    document.querySelectorAll("[data-zoom-src]").forEach((card) => {
      card.addEventListener("click", () => {
        lightboxImg.src = card.dataset.zoomSrc;
        lightboxImg.alt = card.dataset.zoomAlt || "";
        lightbox.hidden = false;
      });
    });
    const close = () => {
      lightbox.hidden = true;
      lightboxImg.removeAttribute("src");
    };
    lightbox.addEventListener("click", close);
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && !lightbox.hidden) close();
    });
  }
})();
