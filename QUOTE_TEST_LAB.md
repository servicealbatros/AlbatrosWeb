# Laborator separat pentru comparația ofertării

Implementat local pe ramura `codex/tecrmi-technical-catalogue`. **Nu este încă
publicat în Render.** Pagina pregătită este `/acuratete/teste`, cu acces master,
și are legătură din pagina existentă de acuratețe.

## Funcții disponibile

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
- **Citirea automată a pozițiilor facturii fiscale nu este încă implementată.**
  Factura se introduce în formularul separat, cu număr, ID, sursă, poziții și
  confirmarea verificării. Statutul „billed” al devizului nu înlocuiește factura.
  Nu se confundă ID-urile facturilor cu cele ale tranzacțiilor DSM.
- Clasificarea PF/PJ nu este disponibilă în oglinda istorică folosită. Este
  confirmată explicit, cu dovadă, înaintea includerii la comparații integral
  eligibile. Citirile native de factură și clasificare pot fi extinse numai
  după verificarea contractelor reale ale DSM.
- Workerul de laborator și filtrul său de rețea **nu sunt încă validate live
  în Render**. Este posibil ca o citire legitimă suplimentară să necesite
  verificare și includere în listă. Un astfel de blocaj nu este prezentat ca
  rezultat corect sau ca ofertă completă.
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
