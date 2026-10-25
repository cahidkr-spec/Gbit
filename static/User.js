
const loginButton = document.getElementById("GirisButon");
const logoutButton = document.getElementById("LogoutButon");

async function updateUserButton() {
    if (!loginButton || !logoutButton) return;

    try {
        const response = await fetch("/api/me");

        if (!response.ok) {
            loginButton.textContent = "Login";
            loginButton.href = "/login";
            logoutButton.hidden = true;
            return;
        }

        const data = await response.json();

        if (data.logged_in) {
            loginButton.textContent = data.username;
          loginButton.removeAttribute("href");
            loginButton.style.cursor = "default";
            logoutButton.hidden = false;
        } else {
            loginButton.textContent = "Login";
            loginButton.href = "/login";
            logoutButton.hidden = true;
        }
    } catch (error) {
        console.error("User check error:", error);
    }
}

if (logoutButton) {
    logoutButton.addEventListener("click", async () => {
        logoutButton.disabled = true;

        try {
            const response = await fetch("/api/logout", {
                method: "POST"
            });

            const data = await response.json();

            if (response.ok && data.success) {
                window.location.href = "/";
            } else {
                alert("Logout failed. Please try again.");
            }
        } catch (error) {
            console.error("Logout error:", error);
            alert("Could not connect to the server.");
        } finally {
            logoutButton.disabled = false;
        }
    });
}

updateUserButton();
