# Alkes makroi

Alkes makroi je Windows desktop aplikacija za izradu i izvršavanje makro naredbi specifičnih za pojedinačne aplikacije.

## Instalacija
1. Preuzmite najnoviji instalacijski program (`alkes-macros_0.1.0_x64-setup.exe`) s [GitHub Releases](https://github.com/MrNevera/alkes-macros/releases).
2. Pokrenite instalacijski program i slijedite upute na zaslonu.

## Korištenje
1. **Odabir aplikacije**: Na desnoj strani zaslona odaberite aktivnu Windows aplikaciju ili proces u kojem želite izvršavati makro naredbe.
2. **Izrada makro naredbe**: Drag-and-drop blokove funkcija (Klik, Tipka, Čekaj, itd.) iz palete na lijevoj strani u sekvenciju u sredini.
3. **Pokretanje**: Kliknite "Pusti (Run)" za izvršavanje makro naredbe. Makro će se izvršiti samo ako je odabrana aplikacija u fokusu.
4. **Spremanje/Učitavanje**: Svoje makro naredbe možete spremiti kao JSON datoteke i kasnije ih učitati.

## Razvoj
Za razvoj su potrebni Rust (sa VS Build Tools 2022) i Node.js/npm.

```bash
git clone https://github.com/MrNevera/alkes-macros.git
cd alkes-macros
npm install
npm run tauri dev
```
