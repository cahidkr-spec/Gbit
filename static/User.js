const logoutButton = document.getElementById("LogoutButon");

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