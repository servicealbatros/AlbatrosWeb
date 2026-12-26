# Haynes din contul de mecanic

## Citire prin laptopul conectat

În Master → **Haynes de pe laptop** (`/acuratete/haynes-local`) există un
conector local separat. Pachetul `haynes_mechanic_bridge` se instalează și se
activează manual în Edge, în sesiunea de mecanic deja autorizată de utilizator.
Instrucțiunile sunt în [README](haynes_mechanic_bridge/README.md).

Browserul citește cele trei rute native permise (identitate, căutare norme,
detalii norme). În Render transmite numai identificarea tehnică, normele,
operațiile incluse și hashurile documentului. Nu exportă sesiunea DSM, CSRF,
parole, contactele clientului sau liniile comerciale.

Codul de asociere se emite numai pentru master, expiră în 2 minute și este de
unică folosință. Cheia laptopului expiră în 8 ore, nu conferă rol în Dashboard
și este păstrată doar în memoria extensiei. Fiecare citire are o rezervare de
5 minute, legată de laptop, VIN, deviz și varianta Haynes. Rezultatele expirate,
contradictorii sau primite de la alt laptop se resping. O citire refuzată de
furnizor nu se reia automat.

Laptopul și fila DSM trebuie să rămână disponibile. Citirile pornite manual
din această pagină rămân teste separate. În oferta editabilă, **Ofertare timpi
Haynes** trimite automat lucrarea laptopului cu același VIN și completează
ciorna când există o singură normă complet verificată. Păstrează tariful și
TVA-ul ofertei, sursa și ID-ul nativ al operației. Norma tehnică și marja de
ofertare sunt separate, folosind calculul existent Albatros.

Rezultatul se păstrează în SQLite legat de cerere. Toate citirile ciornei îl
includ automat; salvarea obișnuită a ofertei materializează aceleași rânduri.
Nu există un al doilea scriitor concurent al fișierului de ciorne. Modificarea
VIN-ului, a solicitării sau a manoperei consilierului împiedică înlocuirea
automată. Interfața păstrează celelalte câmpuri și editările nesalvate.
Repetarea unei cereri active nu dublează extragerea.

Normele incomplete și lucrările multiple cu suprapuneri neconfirmate se
afișează separat, fără însumare în ofertă. Verificarea consilierului rămâne
obligatorie pentru trimitere. Nu se trimit mesaje și nu se schimbă DSM sau
programatorul. În fluxul complet, laptopul conectat pentru același VIN este
preferat la căutarea timpilor; în lipsa lui se păstrează sursele existente.
O nouă căutare în acele surse înlocuiește selecția vechiului rezultat local,
păstrând dovada citirii.

Testele protocolului, ale cititorului și ale formularului de ofertă folosesc
date sintetice și nu dovedesc accesul real din extensie.

## Cititorul separat de pe server

Conectorul automat este `dsm_haynes.py`. Folosește numai cookie-urile și
localStorage din sesiunea mecanicului salvată criptat pe Render. Nu se atașează
la Edge-ul utilizatorului, nu citește parole locale și nu importă sesiunea InPrivate.

## Activare și verificare

1. Master → Autentificare furnizori → DSM mecanic / HaynesPro.
2. Utilizatorul se autentifică în sesiunea Render. O verificare interactivă
   reCAPTCHA/Turnstile se rezolvă numai manual. Dacă furnizorul nu afișează un
   control interactiv sau refuză serverul, este necesar acces autorizat de furnizor.
   Nu se schimbă IP-ul, nu se reutilizează tokenuri de verificare locale și nu
   se încearcă rute alternative pentru a ocoli refuzul.
3. `GET /api/dashboard/master/dsm-mechanic-haynes/status` arată dacă există
   sesiunea serverului. Existența fișierului nu dovedește accesul Haynes.
4. `POST /api/dashboard/master/dsm-mechanic-haynes/read` primește
   `transaction_id`, `vin`, `query` și opțional `gearbox`. Folosește aceleași
   mecanisme de autorizare master ca restul API-ului; nu expune parole sau cookie-uri.
   `dsm_unchanged: true` apare numai după două citiri concordante ale devizului.

Se poate rula și `dsm_haynes_worker.py --transaction-id ID --vin VIN --query
LUCRARE --output RAPORT.json` în mediul robotului. Nu există opțiune de salvare
în DSM. CLI-ul afișează doar starea și numărul de operații găsite.

## Contractul numai pentru citire

Au fost inspectate fișierele client DSM salvate în biblioteca locală:
`haynes.js`, `haynes-implement.js`, `transaction_head.js` și șabloanele Haynes.
Se permit exclusiv:

- GET `/special/transaction/index/{id}` — pagina pentru tokenul CSRF.
- GET `/special/transaction/get_transaction/{id}` — identitatea și liniile existente.
- POST `/client_receptionist/transactions/haynes_repair_time_search/{id}` — numai `haynes_rt_search`.
- POST `/client_receptionist/transactions/haynes_repair_info/{id}` — numai ID-ul
  operației, tipul Haynes și categoria CAR.

Conectorul nu execută JavaScript-ul DSM sau clickuri în catalog. Nu poate
selecta rânduri comerciale, transfera manopere, modifica identificarea mașinii,
crea documente, salva, factura sau schimba programări. Orice alt apel este
refuzat înainte de cererea de rețea. Redirecturile nu sunt urmărite.

## Limite intenționate

Sunt necesare un deviz existent, VIN concordant și identificarea Haynes deja
salvată. Nu se creează un deviz și nu se schimbă mașina pentru o căutare nouă.
Rândurile trebuie să aibă propriul ID, timp numeric și aceleași ID-uri Haynes
ca documentul. Cantitățile, costurile și ciornele istorice nu devin timpi tehnici.

Sunt acoperite distribuția, ambreiajul, uleiul/filtrele, amortizoarele și frânele.
Un disc de ambreiaj nu dovedește un kit complet; o normă pentru un lanț nu
dovedește toate lanțurile/întregul set. Un singur amortizor, flanșele și perechea
de amortizoare sunt operații distincte. Datele neclare rămân pentru verificare.

Conectorul returnează normele individuale și operațiile incluse. Nu produce
un total pentru lucrări multiple fără dovada suprapunerilor și nu publică
automat o ofertă. Este un cititor separat; fluxul existent TecRMI/Inter Cars
nu este înlocuit înaintea validării reale a accesului nou.

Testele folosesc răspunsuri sintetice cu denumiri observate în UI și verifică
inclusiv refuzul scrierilor, nepotrivirile VIN/model, refuzurile furnizorului,
conflictele de timpi și modificările concurente ale documentului. Nu constituie
dovadă de conectare în producție.
