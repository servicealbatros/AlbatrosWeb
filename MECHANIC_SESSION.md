# DSM mecanic / HaynesPro în Render

Consola protejată de autentificare are o intrare `DSM mecanic` separată de DSM
operațional. Intrarea deschide `https://s.servicemanager.q-service.ro/`, indicat
de utilizator pentru contul de mecanic, într-un proces Chromium
propriu, separat de browserul CDP operațional. Alte conexiuni CDP nu pot
selecta accidental fila mecanicului ca filă DSM operațională.
Utilizatorul introduce datele de mecanic direct în consolă.

`mechanic_browser.SessionVault` păstrează criptat cookie-urile și localStorage
numai pentru DSM și WorkshopData. Fișierul este separat:
`<browser-profile-parent>/dsm_mechanic/session.enc`. Parola mecanicului nu este
salvată; conectarea nu modifică vaulturile DSM operaționale.

Contextul consolei este păstrat în conexiunea serverului și salvat periodic
după confirmarea paginii autentificate. Un worker poate folosi
`await mechanic_browser.get_context(browser, create=True)` pentru a restaura
sesiunea într-un context propriu. După utilizare poate apela `persist(context)`
și închide contextul propriu, păstrând profilul operațional intact.

Cookie-urile rămân supuse expirării stabilite de furnizor. După expirare,
utilizatorul reconectează mecanicul din aceeași intrare. Accesul efectiv la
HaynesPro trebuie verificat după autentificarea utilizatorului; existența
fișierului criptat nu dovedește licența ori identificarea corectă a vehiculului.
