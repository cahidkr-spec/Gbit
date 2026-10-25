
let Secilmis = localStorage.getItem("Secilmis") || "All";

const SearchBar = document.getElementById("query");
const TumObjeler = document.querySelectorAll(".Computer, .Mobil, .Game");

function update() {
    const text = SearchBar ? SearchBar.value.trim().toLowerCase() : "";

    TumObjeler.forEach(function (obje) {
        const computer = obje.classList.contains("Computer");
        const mobil = obje.classList.contains("Mobil");
        const game = obje.classList.contains("Game");

        let kategoriyaUyqun = false;

        if (Secilmis === "All") {
            kategoriyaUyqun = computer || mobil || game;
        } else if (Secilmis === "Computer") {
            kategoriyaUyqun = computer;
        } else if (Secilmis === "Mobil") {
            kategoriyaUyqun = mobil;
        } else if (Secilmis === "Game") {
            kategoriyaUyqun = game;
        }

        const ad = obje.querySelector(".title")?.textContent.toLowerCase() || "";
        const tesvir = obje.querySelector(".desc")?.textContent.toLowerCase() || "";
        const id = obje.id.toLowerCase();

        const axtarisUyqun =
            ad.includes(text) ||
            tesvir.includes(text) ||
            id.includes(text);

        obje.style.display =
            kategoriyaUyqun && axtarisUyqun ? "flex" : "none";
    });
}

if (SearchBar) {
    SearchBar.addEventListener("input", update);
}

update();

localStorage.removeItem("Secilmis");
