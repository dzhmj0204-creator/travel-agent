(() => {
  "use strict";

  const form = document.getElementById("login-form");
  const username = document.getElementById("username");
  const password = document.getElementById("password");
  const submit = document.getElementById("login-submit");
  const errorBox = document.getElementById("login-error");
  const nextField = document.getElementById("next-field");

  const params = new URLSearchParams(window.location.search);
  const next = params.get("next") || "/";
  nextField.value = next.startsWith("/") && !next.startsWith("//") ? next : "/";
  if (params.get("error") === "invalid") {
    showError("用户名或密码不正确。");
  }

  function showError(message) {
    errorBox.textContent = message;
    errorBox.hidden = false;
  }

  function clearError() {
    errorBox.textContent = "";
    errorBox.hidden = true;
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    clearError();
    if (!username.value.trim() || !password.value) {
      showError("请填写用户名和密码。");
      (username.value.trim() ? password : username).focus();
      return;
    }
    submit.disabled = true;
    submit.textContent = "验证中…";
    try {
      const response = await fetch("/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({
          username: username.value.trim(),
          password: password.value,
          next: nextField.value
        })
      });
      const payload = await response.json().catch(() => null);
      if (!response.ok) {
        if (response.status === 429) {
          showError(payload?.message || "尝试次数过多，请稍后再试。");
        } else if (response.status === 401) {
          showError("用户名或密码不正确。");
          password.value = "";
          password.focus();
        } else {
          showError(payload?.message || `登录失败（${response.status}）。`);
        }
        return;
      }
      window.location.assign(payload?.next || "/");
    } catch {
      showError("无法连接服务，请确认本地服务仍在运行。");
    } finally {
      submit.disabled = false;
      submit.textContent = "进入行程";
    }
  });

  username.focus();
})();
