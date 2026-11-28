const L = window.I18N || {};

let isLogin = false;
let isSubmitting = false;

const title = document.getElementById("title");
const subtitle = document.getElementById("subtitle");
const actionBtn = document.getElementById("actionBtn");
const toggleText = document.getElementById("toggleText");
const loginBox = document.getElementById("loginBox");

const nameGroup = document.getElementById("nameGroup");
const emailGroup = document.getElementById("emailGroup");
const confirmGroup = document.getElementById("confirmGroup");

const nameInput = document.getElementById("name");
const emailInput = document.getElementById("email");
const passwordInput = document.getElementById("password");
const confirmPasswordInput = document.getElementById("confirmPassword");

if (
    !title ||
    !subtitle ||
    !actionBtn ||
    !toggleText ||
    !nameGroup ||
    !emailGroup ||
    !confirmGroup ||
    !nameInput ||
    !emailInput ||
    !passwordInput ||
    !confirmPasswordInput
) {
    console.error("Login form elements are missing.");
} else {
    function animateBox() {
        if (!loginBox) return;

        loginBox.style.animation = "none";
        void loginBox.offsetWidth;
        loginBox.style.animation = "appear 0.4s ease";
    }

    function connectToggle() {
        const toggleAction = document.getElementById("toggleAction");

        if (!toggleAction) return;

        toggleAction.onclick = () => {
            if (isSubmitting) return;

            if (isLogin) {
                showRegister();
            } else {
                showLogin();
            }
        };

        toggleAction.onkeydown = event => {
            if (event.key === "Enter" || event.key === " ") {
                event.preventDefault();
                toggleAction.click();
            }
        };
    }

    function showRegister() {
        isLogin = false;

        title.textContent = L.register;
        subtitle.textContent = L.register_sub;
        actionBtn.textContent = L.register;

        nameGroup.style.display = "block";
        emailGroup.style.display = "block";
        confirmGroup.style.display = "block";

        nameInput.autocomplete = "username";
        emailInput.autocomplete = "email";
        passwordInput.autocomplete = "new-password";
        confirmPasswordInput.autocomplete = "new-password";

        toggleText.innerHTML =
            L.have_account + ' <span id="toggleAction" tabindex="0" role="button">' + L.login + '</span>';

        connectToggle();
        animateBox();
    }

    function showLogin() {
        isLogin = true;

        title.textContent = L.login;
        subtitle.textContent = L.login_sub;
        actionBtn.textContent = L.login;

        nameGroup.style.display = "block";
        emailGroup.style.display = "none";
        confirmGroup.style.display = "none";

        nameInput.autocomplete = "username";
        passwordInput.autocomplete = "current-password";

        toggleText.innerHTML =
            L.no_account + ' <span id="toggleAction" tabindex="0" role="button">' + L.register + '</span>';

        connectToggle();
        animateBox();
    }

    actionBtn.addEventListener("click", async () => {
        if (isSubmitting) return;

        const username = nameInput.value.trim();
        const email = emailInput.value.trim().toLowerCase();
        const password = passwordInput.value;
        const confirmPassword = confirmPasswordInput.value;

        if (!username || !password) {
            alert(L.fill_login);
            return;
        }

        if (!isLogin) {
            if (!email || !confirmPassword) {
                alert(L.fill_all);
                return;
            }

            if (password !== confirmPassword) {
                alert(L.pw_mismatch);
                return;
            }

            if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
                alert(L.bad_email);
                return;
            }
        }

        isSubmitting = true;
        actionBtn.disabled = true;
        actionBtn.textContent = L.wait;

        try {
            const endpoint = isLogin ? "/api/login" : "/api/register";

            const body = isLogin
                ? {
                    username: username,
                    password: password
                }
                : {
                    username: username,
                    email: email,
                    password: password
                };

            const response = await fetch(endpoint, {
                method: "POST",
                headers: {
                    "Content-Type": "application/json"
                },
                body: JSON.stringify(body)
            });

            const data = await response.json();

            if (!response.ok) {
                alert(data.message || (isLogin ? L.login_failed : L.reg_failed));
                return;
            }

            alert(data.message || (isLogin ? L.login_ok : L.reg_ok));

            if (isLogin) {
                window.location.href = "/downloads";
                return;
            }

            nameInput.value = "";
            emailInput.value = "";
            passwordInput.value = "";
            confirmPasswordInput.value = "";

            showLogin();
        } catch (error) {
            console.error("Authentication error:", error);
            alert(L.connect_err);
        } finally {
            isSubmitting = false;
            actionBtn.disabled = false;
            actionBtn.textContent = isLogin ? L.login : L.register;
        }
    });

    connectToggle();
    showRegister();
}