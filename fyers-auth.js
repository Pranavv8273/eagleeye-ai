(() => {
  "use strict";
  const REDIRECT_URI = "https://pranavv8273.github.io/eagleeye-ai/fyers-auth.html";
  const STATE_KEY = "eagleeye_fyers_oauth_state";
  const APP_KEY = "eagleeye_fyers_oauth_app_id";
  const $ = (id) => document.getElementById(id);
  $("redirectText").textContent = REDIRECT_URI;

  function stripQuery() {
    history.replaceState(null, "", REDIRECT_URI);
  }

  const params = new URLSearchParams(location.search);
  const authCode = params.get("auth_code");
  const returnedState = params.get("state");
  if (authCode || returnedState) {
    const expectedState = sessionStorage.getItem(STATE_KEY);
    const expectedAppId = sessionStorage.getItem(APP_KEY);
    sessionStorage.removeItem(STATE_KEY);
    sessionStorage.removeItem(APP_KEY);
    stripQuery();
    $("loginPanel").classList.add("hidden");
    $("codePanel").classList.remove("hidden");
    if (authCode && returnedState && expectedState && returnedState === expectedState && expectedAppId) {
      $("callbackStatus").textContent = "State verified. Copy this one-time code and use it immediately.";
      $("authCode").value = authCode;
    } else {
      $("callbackStatus").textContent = "Login response could not be verified. Do not use the returned code. Start again.";
      $("authCode").value = "";
      $("copyCode").disabled = true;
    }
  }

  $("startLogin").addEventListener("click", () => {
    const appId = $("appId").value.trim();
    if (!appId || !/^[A-Za-z0-9_-]+-\d+$/.test(appId)) {
      $("callbackStatus").textContent = "Enter a valid FYERS App ID.";
      $("codePanel").classList.remove("hidden");
      return;
    }
    if (!window.crypto || !crypto.getRandomValues) {
      alert("Secure random generation is unavailable in this browser.");
      return;
    }
    const bytes = crypto.getRandomValues(new Uint8Array(24));
    const state = Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
    sessionStorage.setItem(STATE_KEY, state);
    sessionStorage.setItem(APP_KEY, appId);
    const query = new URLSearchParams({
      client_id: appId,
      redirect_uri: REDIRECT_URI,
      response_type: "code",
      state
    });
    location.assign("https://api-t1.fyers.in/api/v3/generate-authcode?" + query.toString());
  });

  $("copyCode").addEventListener("click", async () => {
    const value = $("authCode").value;
    if (!value) return;
    try {
      await navigator.clipboard.writeText(value);
      $("callbackStatus").textContent = "One-time auth code copied. Use it in the protected GitHub Actions workflow now.";
    } catch (_) {
      $("authCode").focus();
      $("authCode").select();
      document.execCommand("copy");
      $("callbackStatus").textContent = "Select and copy the one-time auth code. Use it in the protected workflow.";
    }
  });
})();
