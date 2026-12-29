
const IS_LOCAL = true; // Forcé en local pour éviter Render
const TERRA_API = "http://localhost:8000/api/v1";
const TERRA_WS = "ws://localhost:8000/ws";
const SESSION_KEY = "terra_session_v2";

/* fetch avec délai maximal : si le backend ne répond plus, la requête est
   abandonnée au lieu de laisser l'interface bloquée en chargement infini.
   45 s : assez large pour un démarrage à froid de l'hébergeur (mise en veille). */
const FETCH_TIMEOUT_MS = 45000;
function _fetchAvecDelai(url, options) {
  const ctl = new AbortController();
  const t = setTimeout(() => ctl.abort(), FETCH_TIMEOUT_MS);
  return fetch(url, Object.assign({}, options, { signal: ctl.signal })).finally(
    () => clearTimeout(t),
  );
}

/* ---------- Session ---------- */
function getSession() {
  try {
    return JSON.parse(localStorage.getItem(SESSION_KEY));
  } catch (e) {
    return null;
  }
}
function setSession(s) {
  localStorage.setItem(SESSION_KEY, JSON.stringify(s));
}
function clearSession() {
  localStorage.removeItem(SESSION_KEY);
}

/* Profil de l'utilisateur connecté : {id, id_uuid, nom, role} */
function getCurrentUser() {
  const s = getSession();
  if (!s || !s.profil) return null;
  return Object.assign({ role: s.role }, s.profil);
}

/* ---------- Connexion / déconnexion ---------- */
async function login(email, motDePasse) {
  let r;
  try {
    r = await _fetchAvecDelai(TERRA_API + "/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email: email, mot_de_passe: motDePasse }),
    });
  } catch (e) {
    return {
      ok: false,
      msg: "Serveur en cours de démarrage ou injoignable. Veuillez réessayer dans quelques secondes (mise en veille).",
    };
  }
  const data = await r.json().catch(() => ({}));
  if (!r.ok)
    return {
      ok: false,
      msg: data.detail || "Email ou mot de passe incorrect.",
    };
  setSession({
    access_token: data.access_token,
    refresh_token: data.refresh_token,
    role: data.role,
    profil: data.profil,
  });
  return { ok: true, role: data.role, user: data.profil };
}

function logout() {
  // L'espace administrateur possède sa propre page de connexion.
  const inAdmin = location.pathname.includes("/admin/");
  clearSession();
  location.href = inAdmin ? "login.html" : _rootPath() + "index.html";
}
function _rootPath() {
  return location.pathname.includes("/pages/") ||
    location.pathname.includes("/admin/")
    ? "../"
    : "";
}

/* À appeler en haut de chaque page protégée : vérifie le rôle
   stocké (le backend re-vérifie de toute façon chaque requête). */
function requireRole(role) {
  const u = getCurrentUser();
  if (!u || u.role !== role) {
    location.href =
      role === "administrateur" ? "login.html" : _rootPath() + "index.html";
    return null;
  }
  return u;
}

/* ---------- Renouvellement de session (connexion permanente) ----------
   Quand l'access_token expire (401), on l'échange contre un neuf via
   le refresh_token — l'utilisateur n'est JAMAIS déconnecté tant que
   sa session Supabase est renouvelable. « Single-flight » : si dix
   requêtes échouent en même temps, UN seul refresh part. */
let _refreshEnCours = null;
async function _rafraichirSession() {
  if (_refreshEnCours) return _refreshEnCours;
  _refreshEnCours = (async () => {
    const s = getSession();
    if (!s || !s.refresh_token) return false;
    try {
      const r = await _fetchAvecDelai(TERRA_API + "/auth/refresh", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ refresh_token: s.refresh_token }),
      });
      if (!r.ok) return false;
      const d = await r.json();
      setSession({
        access_token: d.access_token,
        refresh_token: d.refresh_token,
        role: d.role,
        profil: d.profil,
      });
      return true;
    } catch (e) {
      return false;
    }
  })();
  try {
    return await _refreshEnCours;
  } finally {
    _refreshEnCours = null;
  }
}

async function api(path, opts) {
  opts = opts || {};
  const methode = opts.method || "GET";
  const _requete = () => {
    const s = getSession();
    return _fetchAvecDelai(TERRA_API + path, {
      method: methode,
      headers: Object.assign(
        { "Content-Type": "application/json" },
        s ? { Authorization: "Bearer " + s.access_token } : {},
      ),
      body: opts.body ? JSON.stringify(opts.body) : undefined,
    });
  };

  let r;
  try {
    r = await _requete();
  } catch (e) {
    // Erreur réseau : les GET (idempotents) ont droit à une 2e chance
    if (methode === "GET" && !opts._retente) {
      await new Promise((res) => setTimeout(res, 400));
      return api(path, Object.assign({}, opts, { _retente: true }));
    }
    const err = new Error(
      "Serveur en cours de démarrage ou injoignable. Veuillez réessayer dans quelques secondes.",
    );
    if (!opts.silent && typeof toast === "function") toast(err.message, "err");
    throw err;
  }

  // Token expiré : on renouvelle la session PUIS on rejoue la requête.
  if (r.status === 401 && getSession() && !opts._apresRefresh) {
    const ok = await _rafraichirSession();
    if (ok) return api(path, Object.assign({}, opts, { _apresRefresh: true }));
    logout(); // refresh impossible → vraie fin de session
    throw new Error("Session expirée");
  }

  // 5xx transitoire (ex. micro-coupure Supabase) : retry des GET très rapide en local
  if (r.status >= 500 && methode === "GET" && (!opts._retries || opts._retries < 3)) {
    const tentatives = (opts._retries || 0) + 1;
    // Attente très courte (200ms) pour ne pas bloquer l'interface
    await new Promise((res) => setTimeout(res, 200));
    return api(path, Object.assign({}, opts, { _retries: tentatives }));
  }

  if (!r.ok) {
    let detail = "Erreur " + r.status;
    try {
      const j = await r.json();
      if (j.detail) detail = j.detail;
    } catch (e) {}
    const err = new Error(detail);
    if (!opts.silent && typeof toast === "function") toast(detail, "err");
    throw err;
  }
  if (r.status === 204) return null;
  return r.json();
}
