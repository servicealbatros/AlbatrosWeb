# Laborator separat pentru comparația ofertării

Publicat în workerul Render de test, din ramura `codex/render-robot-linux`.
Pagina este `/acuratete/teste`, cu acces master, și are legătură din pagina
existentă de acuratețe. Datele și rezultatele laboratorului sunt separate de
cererile și programările operaționale.

## Funcții disponibile

- Două tabele aliniate, ofertare robot și ofertare consilier, cu aceleași devize
  în aceeași ordine. Fiecare rând deschide detaliul comparativ. Referința poate
  fi schimbată între oferta consilierului și factura finală.
- Pentru fiecare document: coduri găsite / repere comparabile, procentul de
  coduri găsite și procentul confirmat integral. Numitorul grupează codul,
  producătorul și unitatea; cantitățile pozițiilor duplicate se însumează.
  Codurile incomplete rămân în numitor, cu avertizare. În modul OE, reperele
  aftermarket sunt excluse explicit și numărate separat.
- Un cod prezent între candidați înseamnă numai „cod găsit”. Nu dovedește
  aplicabilitatea, cantitatea, unitatea sau precizia ofertării. Confirmarea
  integrală folosește doar piesele validate din predicția inițială; corecțiile
  umane nu îi îmbunătățesc retroactiv procentul. Fără rulare ori referință
  verificată se afișează „—”, nu 0% sau 100%. Aceste diagnostice nu modifică
  scorul existent de acuratețe pe lot.
- Loturi de maximum 20 de cazuri, căutare după mașină, deviz sau lucrare.
- Solicitare inițială și dovada sursei, distincte de documentele consilierului.
- Trei coloane: rezultatul robotului, oferta consilierului și factura fiscală.
- Poziții comparate după cod, producător, cantitate și unitate. Codurile
  alternative și schimbările de marcă rămân de explicat.
- Ore normate, ore ofertate și ore facturate; diferența de ore este calculată
  numai după confirmarea aceluiași conținut al lucrării.
- Evidențierea pozițiilor adăugate pe factură, fără a le declara automat erori.
- Rulări individuale sau coadă secvențială pentru lot; stări distincte pentru
  date lipsă, așteptare, rulare, rezultat de verificat și citire nereușită.
- Export CSV fără nume, telefoane sau VIN complet, cu protecție pentru formule.

Datele sunt salvate exclusiv în
`ALBATROS_DATA_DIR/quote_test_lab/laboratory.sqlite3` și în directorul privat
`quote_test_lab/runs/<run_id>`. Nu se scrie în baza de cereri, ofertele active,
programări sau evaluările de acuratețe operațională. Nu există acțiune de
trimitere WhatsApp, aprobare ofertă sau comandă de piese.

## Rularea independentă în Render

Cantitățile și unitățile explicite din atributul nativ `amount` sunt păstrate
în candidați și în propunere (de exemplu `1 piece` sau `1 Kit`). Un număr fără
unitate, un interval ori o valoare presupusă nu devine cantitate confirmată.
Aceasta este cantitatea din planșa de ansamblu, nu o validare a reparației.
O piesă este promovată în rezultatul validat numai dacă are aplicabilitate
nativă FULLY, fără filtre deschise, opțiune unică, cantitate și unitate explicite
și fără note care cer verificarea conținutului reparației. Cantitatea trebuie
confirmată pentru operația de reparație, nu doar pentru întregul ansamblu auto.
O potrivire de grup
`match=1` nu dovedește aplicabilitatea.

Manopera păstrează separat normele fiecărei operații și subtotalurile pentru
subpoziții native reconciliate. Un subtotal parțial nu este prezentat ca totalul
ofertei. Varianta Standard poate fi folosită pentru o cutie manuală confirmată
numai când toate celelalte variante sunt explicit pentru cutia automată.

La rerulare, detaliul arată progresul față de ultima rulare încheiată salvată pe
aceeași intrare sigilată. Referințele consilierului rămân exclusiv în comparație;
nu furnizează robotului coduri, cantități, condiții tehnice sau ore.

Workerul primește o proiecție fixă: VIN, vehicul, solicitare, sursa solicitării
și eventuala operație aleasă din catalog. Codurile, cantitățile, prețurile și
orele consilierului/facturii nu intră în această proiecție. Intrarea are o
amprentă SHA-256; modificarea ei invalidează rezultatul vechi.

Se reutilizează browserul Chromium al robotului din Render. Sesiunea AutoTotal
este copiată numai în memoria unui context temporar, cu cookie-uri/local storage
limitate la AutoTotal; filele existente nu sunt navigate sau închise. Contextul
temporar este închis la final. POST-urile sunt limitate la lista explicită de
citiri deja cunoscute ale catalogului. Rutele de coș/comandă și orice alte
POST-uri sunt blocate. Materialele de autentificare nu sunt exportate.

Procesul de test primește un director propriu pentru date și indicii despre
vehicul. Astfel, mecanismele vechi de reutilizare a istoricului nu găsesc
cererile sau codurile din producție. Variabilele pentru mesagerie și cheile de
administrare nu sunt transmise copilului. Rezultatele și variantele originale
sunt păstrate; o revizuire umană este înregistrată separat, cu sursa verificării.

Operațiile cu mai multe variante nu sunt rezolvate alegând timpul maxim.
Operatorul poate selecta operația exactă și varianta de timp disponibilă în
sursă. Piesele cu cantitate/unitate neconfirmată rămân variante de verificat.
Operatorul poate valida numai coduri deja apărute în rezultatul independent;
nu poate introduce în acest pas codul din factura consilierului.

## Referințe și limite actuale

- „Pregătește 20 din DSM” citește oglinda disponibilă, cu SQLite `mode=ro`.
  Nu pornește sincronizări/importuri. Sunt candidați, nu teste executate și nu
  clienți PF confirmați prin presupunere.
- „Citește oferta din DSM” folosește un ID exact de deviz și confirmă VIN-ul,
  codul documentului și legătura explicită cu oferta inițială. Dacă legătura
  nu este univocă, se păstrează starea de verificat.
- Sonda protejată `reference-probe` citește documentele exacte în sesiunile
  existente. Confirmă relația ofertă → deviz facturat → factură fiscală prin
  identificatorii nativi. Factura este în spațiul `/fas/cashier/invoices/`,
  distinct de tranzacții; statutul „billed” al devizului nu o înlocuiește.
  Tabelul fiscal furnizează codul, producătorul, cantitatea și unitatea; orele
  se preiau numai din pozițiile de manoperă cu unitate explicită orară.
- PF/PJ se verifică prin discriminatorul nativ `individual`/`legal`.
  Nu se exportă numele, telefonul sau identificatorii fiscali ai clientului.
- Pentru lotul real inițial s-au sigilat 20 de intrări și cele două seturi de
  referințe înainte de lansarea robotului. Verificarea documentelor de
  referință nu înseamnă că ofertarea robotului a reușit.
- Rulările live păstrează etapa și clasa erorii, fără textul privat al
  excepțiilor. Piesele capturate rămân salvate dacă citirea orelor eșuează.
  Citirile suplimentare se validează înainte de extinderea listei de rețea;
  blocajele nu sunt prezentate ca oferte corecte sau complete.
- O validare umană a variantelor este etichetată în detaliu și în export.
  Nu este raportată ca identificare integral automată sau ca procent de
  precizie demonstrat pe 20 de cazuri.

## Previzualizare locală

`quote_test_preview.py` rulează numai pe `127.0.0.1`. Dezactivează rularea din
catalog în previzualizare. Loturile și formularele pot fi explorate normal.
Lotul pilot din această sesiune conține 20 de candidați reali din copia DSM
importată la 12 octombrie 2026; **0/20 comparații reale sunt executate**.

```powershell
python quote_test_preview.py --root 'C:\cale\laborator-local' --port 8931
```

Opțional: `--seed <cases.private.json> --mirror <dsm_history.sqlite3>` încarcă
preselecția în laborator fără să modifice baza sursă. Nu publica fișierele
private sau baza de laborator în Git.

## Verificări

```powershell
python -m unittest test_quote_test_lab.py test_quote_test_routes.py test_technical_benchmark.py test_technical_benchmark_cli.py test_tecrmi_technical_catalogue.py test_labour_independent.py test_labour_accuracy.py test_reception_bridge.py
python -m unittest test_cloud_access.py
```

Acestea sunt verificări de cod cu fixture-uri sintetice și baze temporare,
distincte de cele 20 de comparații reale. Interfața a fost verificată în browser
pe mobil și la rezoluție de laptop: încărcare lot, căutare, deschidere caz,
formular ofertă/factură și lipsa depășirii lățimii paginii pe desktop.

Publicarea acestui increment necesită actualizarea serviciului Render existent.
Brief-ul inițial cere „nu modifica producția”; până la confirmarea publicării,
implementarea rămâne locală și serviciul Render nu este modificat.

Blocarea accesului la furnizor nu produce 0% și nu înlocuiește rezultatele anterioare cu o falsă regresie. Nu se reîncearcă ocolind refuzul; este necesară restabilirea accesului autorizat.
