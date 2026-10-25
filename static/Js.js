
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

        title.textContent = "Register";
        subtitle.textContent = "Create your account to get started.";
        actionBtn.textContent = "Register";

        nameGroup.style.display = "block";
        emailGroup.style.display = "block";
        confirmGroup.style.display = "block";

        nameInput.autocomplete = "username";
        emailInput.autocomplete = "email";
        passwordInput.autocomplete = "new-password";
        confirmPasswordInput.autocomplete = "new-password";

        toggleText.innerHTML =
            'Already have an account? <span id="toggleAction" tabindex="0" role="button">Login</span>';

        connectToggle();
        animateBox();
    }

    function showLogin() {
        isLogin = true;

        title.textContent = "Login";
        subtitle.textContent = "Welcome back! Login to your account.";
        actionBtn.textContent = "Login";

        nameGroup.style.display = "block";
        emailGroup.style.display = "none";
        confirmGroup.style.display = "none";

        nameInput.autocomplete = "username";
        passwordInput.autocomplete = "current-password";

        toggleText.innerHTML =
            'Don\'t have an account? <span id="toggleAction" tabindex="0" role="button">Register</span>';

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
            alert("Username and password are required!");
            return;
        }

        if (!isLogin) {
            if (!email || !confirmPassword) {
                alert("All fields are required!");
                return;
            }

            if (password !== confirmPassword) {
                alert("Passwords do not match!");
                return;
            }

            if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
                alert("Please enter a valid email address!");
                return;
            }
        }

        isSubmitting = true;
        actionBtn.disabled = true;
        actionBtn.textContent = "Please wait...";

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
                alert(data.message || (isLogin ? "Login failed!" : "Registration failed!"));
                return;
            }

            alert(data.message || (isLogin ? "Login successful!" : "Registration successful!"));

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
            alert("Could not connect to the server. Please try again.");
        } finally {
            isSubmitting = false;
            actionBtn.disabled = false;
            actionBtn.textContent = isLogin ? "Login" : "Register";
        }
    });

    connectToggle();
    showRegister();
}
