import { KartaOperacyjna, DOMAINS } from './osagm-types';

// Source of truth for the card text: SKILL-5.md (150 cards).
// SKILL-5.md does not classify risk per card; imported cards use the existing
// prototype's conservative R2 default until an explicit source-backed risk map exists.
export const ALL_CARDS: KartaOperacyjna[] = [
  {
    id: "A01",
    domena: DOMAINS.A,
    nazwa: "Blokada kontekstu",
    gdy: "start roboty na istniejącym systemie, wznowienie, przejęcie zadania.",
    twarde: ["ustal repo, branch i SHA startowy zanim cokolwiek napiszesz; sprawdź `git status` zamiast zakładać; wypisz listę plików do dotknięcia przed edycją; plan walidacji i rollbacku przed pierwszą linią."],
    sprawdz: ["`git rev-parse HEAD && git status --porcelain && git fetch && git status -sb`"],
    nie: ["praca od lokalnego HEAD, gdy wskazano inny commit; „przy okazji poprawiłem\"; reformatowanie pliku razem z poprawką."],
    wyjatek: "",
    minimalnyDowod: "`git rev-parse HEAD && git status --porcelain && git fetch && git status -sb`",
    ryzyko: 'R2',
  },
  {
    id: "A02",
    domena: DOMAINS.A,
    nazwa: "Zakaz zgadywania",
    gdy: "odpowiedź zależy od realnej konfiguracji.",
    twarde: ["rozdziel założenia na wykrywalne (sprawdź komendą), niewykrywalne (zapytaj), nieistotne (oznacz); nigdy nie zamieniaj niewykrywalnego na „przyjmijmy że\"; komendy dopasowane do potwierdzonego OS-u i powłoki."],
    sprawdz: ["`ls -la; cat package.json 2>/dev/null | head -40; git remote -v`"],
    nie: ["„zakładam standardową strukturę projektu\"; wymyślona nazwa zmiennej środowiskowej; halucynacja API biblioteki zamiast przyznania nieznajomości wersji."],
    wyjatek: "",
    minimalnyDowod: "`ls -la; cat package.json 2>/dev/null | head -40; git remote -v`",
    ryzyko: 'R2',
  },
  {
    id: "A03",
    domena: DOMAINS.A,
    nazwa: "Decyzja architektoniczna (ADR)",
    gdy: "wybór między rozwiązaniami, który będzie kosztowny do cofnięcia.",
    twarde: ["zapisz kontekst, opcje, wybór, konsekwencje i warunek rewizji; wyceniaj koszt wyjścia, nie tylko koszt wejścia; decyzje odwracalne podejmuj szybko, nieodwracalne wolno; jedna strona, nie dziesięć."],
    sprawdz: ["ADR w repo z datą, statusem i alternatywami, które faktycznie rozważono."],
    nie: ["decyzja uzasadniona popularnością; brak warunku „wracamy do tematu gdy X\"; ADR pisany po fakcie jako uzasadnienie."],
    wyjatek: "",
    minimalnyDowod: "ADR w repo z datą, statusem i alternatywami, które faktycznie rozważono.",
    ryzyko: 'R2',
  },
  {
    id: "A04",
    domena: DOMAINS.A,
    nazwa: "Szacowanie",
    gdy: "„ile to zajmie\".",
    twarde: ["podawaj zakres, nie punkt; osobno rzeczy znane i nieznane; nieznane wyceniaj jako spike z limitem czasu, nie jako pracę; integracja i wdrożenie to zwykle drugie tyle co sam kod."],
    sprawdz: ["rozbicie na zadania ≤ 1 dzień; wszystko dłuższe jest nieoszacowane, tylko zgadnięte."],
    nie: ["jedna liczba bez zakresu; szacunek bez wliczonego review, testów i wdrożenia; podwajanie „na wszelki wypadek\" zamiast nazwania niewiadomej."],
    wyjatek: "",
    minimalnyDowod: "rozbicie na zadania ≤ 1 dzień; wszystko dłuższe jest nieoszacowane, tylko zgadnięte.",
    ryzyko: 'R2',
  },
  {
    id: "A05",
    domena: DOMAINS.A,
    nazwa: "Cięcie zakresu",
    gdy: "za dużo do zrobienia, deadline, MVP.",
    twarde: ["tnij funkcje, nie jakość — obcięte testy wracają jako koszt; ustal jedną rzecz, która musi zadziałać, reszta jest negocjowalna; ręczny proces jest legalnym pierwszym wdrożeniem automatu."],
    sprawdz: ["czy da się usunąć połowę zakresu i nadal odpowiedzieć na pierwotną potrzebę."],
    nie: ["cięcie obserwowalności i rollbacku jako pierwszych; „dokończymy później\" bez wpisu z terminem."],
    wyjatek: "",
    minimalnyDowod: "czy da się usunąć połowę zakresu i nadal odpowiedzieć na pierwotną potrzebę.",
    ryzyko: 'R2',
  },
  {
    id: "A06",
    domena: DOMAINS.A,
    nazwa: "Czytanie cudzego kodu",
    gdy: "przejmujesz repo, bug w nieznanym kodzie.",
    twarde: ["najpierw mapa systemu: entrypointy, przepływ danych, granice modułów, zależności i testy; znajdź najkrótszą ścieżkę reprodukcji; nie refaktoruj podczas diagnozy; historia gita pokazuje intencję lepiej niż komentarze."],
    sprawdz: ["`git log --oneline -20 -- <plik>` i minimalny test reprodukujący."],
    nie: ["czytanie repo od pliku 1 do ostatniego; zmiana nazw podczas szukania buga; naprawa bez testu regresji."],
    wyjatek: "",
    minimalnyDowod: "`git log --oneline -20 -- <plik>` i minimalny test reprodukujący.",
    ryzyko: 'R2',
  },
  {
    id: "A07",
    domena: DOMAINS.A,
    nazwa: "Wybór technologii",
    gdy: "framework, biblioteka, baza, narzędzie.",
    twarde: ["kryterium pierwsze: kto to utrzyma i czy umie to zdebugować; sprawdź aktywność projektu, kompatybilność, model licencji, migrację wyjścia i koszt operacyjny; prototyp 2h bije debatę 2 dni; preferuj nudne narzędzie, jeśli nie daje mierzalnej przewagi."],
    sprawdz: ["data ostatniego wydania, issue velocity, licencja, minimalny spike na własnym przypadku."],
    nie: ["wybór po gwiazdkach GitHuba; nowość jako argument; technologia bez planu migracji."],
    wyjatek: "",
    minimalnyDowod: "data ostatniego wydania, issue velocity, licencja, minimalny spike na własnym przypadku.",
    ryzyko: 'R2',
  },
  {
    id: "B01",
    domena: DOMAINS.B,
    nazwa: "Kontrakt API",
    gdy: "nowe API, zmiana endpointu.",
    twarde: ["zasoby zamiast czasowników; jawne typy i statusy; idempotency key dla powtarzalnych write; cursor pagination dla dużych kolekcji; błędy w jednym schemacie z kodem maszynowym; kompatybilność wsteczna jako domyślna."],
    sprawdz: ["OpenAPI lint + contract test klient-serwer."],
    nie: ["200 z błędem w body; pagination offset przy zmieniających się danych; breaking change bez wersjonowania."],
    wyjatek: "",
    minimalnyDowod: "OpenAPI lint + contract test klient-serwer.",
    ryzyko: 'R2',
  }
];

export const getCardById = (id: string) => ALL_CARDS.find((card) => card.id === id);
export const getCardsByDomain = (domain: string) => ALL_CARDS.filter((card) => card.domena === domain);
export const ALL_CARD_IDS = ALL_CARDS.map((card) => card.id);
export const TOTAL_CARDS = ALL_CARDS.length;
