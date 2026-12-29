(() => {
  let deferredPrompt = null;

  const isStandalone = () =>
    window.matchMedia("(display-mode: standalone)").matches ||
    window.navigator.standalone === true;

  const updateStatus = (text) => {
    document.querySelectorAll("[data-pwa-status]").forEach((el) => {
      el.textContent = text;
    });
  };

  const setInstallButtonsVisible = (visible) => {
    document.querySelectorAll("[data-pwa-install]").forEach((btn) => {
      btn.hidden = !visible;
    });
  };

  const updateOfflineBanner = () => {
    const offline = !navigator.onLine;
    document.querySelectorAll("[data-offline-banner]").forEach((el) => {
      el.hidden = !offline;
    });
  };

  const bindInstallButtons = () => {
    document.querySelectorAll("[data-pwa-install]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        if (!deferredPrompt) {
          return;
        }
        const promptEvent = deferredPrompt;
        deferredPrompt = null;
        setInstallButtonsVisible(false);
        try {
          await promptEvent.prompt();
          const result = await promptEvent.userChoice;
          if (result && result.outcome === "accepted") {
            updateStatus("Installing app…");
          } else {
            updateStatus("Browser tab (install dismissed)");
          }
        } catch (_err) {
          updateStatus("Browser tab");
        }
      });
    });
  };

  window.addEventListener("beforeinstallprompt", (event) => {
    event.preventDefault();
    deferredPrompt = event;
    if (!isStandalone()) {
      setInstallButtonsVisible(true);
      updateStatus("Ready to install");
    }
  });

  window.addEventListener("appinstalled", () => {
    deferredPrompt = null;
    setInstallButtonsVisible(false);
    updateStatus("Installed (standalone app)");
  });

  window.addEventListener("online", updateOfflineBanner);
  window.addEventListener("offline", updateOfflineBanner);

  document.addEventListener("DOMContentLoaded", () => {
    updateOfflineBanner();
    bindInstallButtons();
    if (isStandalone()) {
      setInstallButtonsVisible(false);
      updateStatus("Installed (standalone app)");
    } else if (deferredPrompt) {
      setInstallButtonsVisible(true);
      updateStatus("Ready to install");
    }
  });

  if ("serviceWorker" in navigator) {
    window.addEventListener("load", () => {
      navigator.serviceWorker
        .register("/sw.js", { scope: "/" })
        .catch(() => {
          // Silently ignore registration failures in unsupported contexts.
        });
    });
  }
})();
