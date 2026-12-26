# Albatros Haynes — citire locală

Această extensie rămâne pe laptopul cu sesiunea DSM/Haynes a mecanicului.
Render primește normele de manoperă și metadatele tehnice necesare legării
lor de mașină. Nu primește parola, cookie-urile sau tokenul CSRF DSM.

## Conectare manuală

1. Dezarhivează pachetul într-un dosar stabil.
2. În Edge, deschide `edge://extensions`, activează Mod dezvoltator și folosește
   **Încarcă extensia dezarhivată** pentru acest dosar.
3. Pentru fila de mecanic InPrivate, activează tu **Permite în InPrivate** la
   detaliile acestei extensii. Păstrează separat contul DSM operațional.
4. Deschide fila normală a unui **deviz existent, deja identificat în Haynes**,
   în sesiunea mecanicului. O filă `view-source:` nu poate fi folosită.
5. În Albatros: **Master → Haynes de pe laptop → Generează cod de conectare**.
6. În fila DSM apasă pictograma extensiei, lipește codul și apasă
   **Conectează această filă**. Codul este de unică folosință, valabil 2 minute.
7. În pagina master selectează laptopul, introdu lucrarea și pornește citirea.
   Extensia verifică lucrările la aproximativ 30 secunde cât browserul este deschis.

Conectarea limitată la citiri Haynes expiră după 8 ore și se poate opri din
extensie sau revoca din master. Laptopul trebuie să fie pornit, iar fila și
sesiunea DSM să rămână disponibile. Expirarea sesiunii sau refuzul furnizorului
oprește citirea; nu se fac reconectări ori rezolvări CAPTCHA automate.

## Ce poate face

- Primește numai lucrări de citire destinate acestui laptop.
- Citește devizul existent pentru verificarea VIN-ului și a variantei Haynes.
- Folosește numai apelurile native pentru căutarea timpilor și detaliile lor.
- Compară documentul înainte și după citire. Transmite identificarea tehnică,
  normele și hashurile de integritate; nu transmite contactele sau liniile comerciale DSM.
- Render verifică rezultatul, păstrează timpii individuali și marchează neclaritățile.

Nu există funcții de salvare, transfer, facturare, editare sau creare DSM.
Nu se execută handler-ele paginii și nu se apasă butoane în DSM. Citirile
pornite din „Ofertare timpi Haynes” sunt legate de acea ofertă: Render completează
automat manopera din ciornă numai când norma este verificată și valorile
consilierului nu au fost modificate. Citirile de test pornite separat din
Master nu completează o ofertă. Nu se schimbă programatorul.

Permisiunile extensiei sunt `activeTab`, `scripting`, `storage`, `alarms` și
accesul la originea HTTPS Albatros din Render. Nu cere acces permanent la toate
site-urile, la cookie-uri, la parole sau la alte file. Accesul temporar la fila
DSM începe numai după ce o activezi din pictograma extensiei.

Documentație primară: [activeTab](https://developer.chrome.com/docs/extensions/develop/concepts/activeTab),
[Scripting](https://developer.chrome.com/docs/extensions/reference/api/scripting),
[Incognito](https://developer.chrome.com/docs/extensions/reference/manifest/incognito).
