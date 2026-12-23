// French/English switch. The markup and app.js stay in English; this layer
// translates visible interface text in place, including text rendered later.
// Offer content (titles, companies, search names) is marked translate="no".
const FR = {
  // Navigation and frame
  "WORKSPACE": "ESPACE",
  "Opportunity radar": "Radar d’offres",
  "Saved searches": "Recherches",
  "My applications": "Mes candidatures",
  "Telegram delivery": "Alertes Telegram",
  "Accounts": "Comptes",
  "Monitoring": "Supervision",
  "User activity": "Activité des comptes",
  "Blocked recruiters": "Recruteurs bloqués",
  "YOUR PERSONAL WATCHER": "VOTRE VEILLE PERSONNELLE",
  "Find it early.": "Trouvez-la en premier.",
  "Make your next move.": "Passez à l’action.",
  "THE FRENCH JOB RADAR": "LE RADAR DE L’EMPLOI EN FRANCE",
  "Light mode": "Mode clair",
  "Dark mode": "Mode sombre",
  "Password": "Mot de passe",
  "Sign out": "Déconnexion",
  "Radar online": "Radar en ligne",
  "Monitoring stopped": "Surveillance arrêtée",
  "Connecting to your radar…": "Connexion au radar…",
  "Built for your next chapter.": "Pour votre prochain chapitre.",
  // Radar
  "A HEAD START ON YOUR NEXT ROLE": "UNE LONGUEUR D’AVANCE",
  "Your opportunity radar": "Votre radar d’offres",
  "Fresh opportunities. One feed. Your next move starts here.":
    "Les offres fraîches, en un seul fil. Tout commence ici.",
  "＋ New search": "＋ Nouvelle recherche",
  "All sources": "Toutes les sources",
  "No source is being watched yet": "Aucune source surveillée pour l’instant",
  "Cooling down": "En pause",
  "Needs attention": "À vérifier",
  "Tracked websites": "Sites surveillés",
  "AI assistant (MCP)": "Assistant IA (MCP)",
  "Getting started guide": "Guide de démarrage",
  "Email or username": "E-mail ou nom d’utilisateur",
  "Create a free account": "Créer un compte gratuit",
  "New here?": "Nouveau ici ?",
  "Already have an account?": "Déjà un compte ?",
  "Create your account": "Créez votre compte",
  "Email": "E-mail",
  "Confirm password": "Confirmer le mot de passe",
  "Forgot password?": "Mot de passe oublié ?",
  "Forgot your password?": "Mot de passe oublié ?",
  "Enter the email you signed up with and we’ll send you a link to choose a new password.": "Saisissez l’e-mail de votre inscription : vous recevrez un lien pour choisir un nouveau mot de passe.",
  "Back to sign in": "Retour à la connexion",
  "Send reset link": "Envoyer le lien",
  "If an account uses this email, a reset link is on its way. Check your spam folder too.": "Si un compte utilise cet e-mail, un lien de réinitialisation arrive. Vérifiez aussi vos spams.",
  "Choose a new password": "Choisissez un nouveau mot de passe",
  "You’ll be signed out on all your devices.": "Vous serez déconnecté de tous vos appareils.",
  "Save new password": "Enregistrer le mot de passe",
  "This reset link has expired or was already used.": "Ce lien a expiré ou a déjà été utilisé.",
  "Too many reset requests. Try again later.": "Trop de demandes. Réessayez plus tard.",
  "At least 10 characters": "10 caractères minimum",
  "Job boards and company career sites checked every minute.": "Sites d’emploi et pages carrières vérifiés chaque minute.",
  "New offers on your phone through your own Telegram bot.": "Les nouvelles offres sur votre téléphone via votre propre bot Telegram.",
  "Private searches, priority companies and blocked recruiters.": "Recherches privées, entreprises prioritaires et recruteurs bloqués.",
  "The two passwords don’t match.": "Les deux mots de passe ne correspondent pas.",
  "Welcome to Job Watcher": "Bienvenue sur Job Watcher",
  "Get offers on Telegram": "Recevez les offres sur Telegram",
  "Create your first search": "Créez votre première recherche",
  "Ask Claude about your offers": "Interrogez Claude sur vos offres",
  "Your radar is running": "Votre radar est lancé",
  "Skip guide": "Passer le guide",
  "Back": "Retour",
  "Let’s start": "C’est parti",
  "Go to my radar": "Aller à mon radar",
  "Find my chat": "Trouver ma conversation",
  "Save and send a test message": "Enregistrer et envoyer un message de test",
  "Create my first search": "Créer ma première recherche",
  "Open the AI assistant page": "Ouvrir la page Assistant IA",
  "Add Job Watcher to Claude": "Ajouter Job Watcher à Claude",
  "Connector URL": "URL du connecteur",
  "Copy": "Copier",
  "AUTOMATION": "AUTOMATISATION",
  "Update your statuses automatically": "Mettre à jour vos statuts automatiquement",
  "Connect an automation tool such as n8n so you don’t have to update statuses by hand. For example, your tool can read recruiters’ replies in your mailbox and mark an application as rejected. Job Watcher itself never reads your emails.":
    "Connectez un outil d’automatisation comme n8n pour ne plus mettre à jour vos statuts à la main. Votre outil peut par exemple lire les réponses des recruteurs dans votre messagerie et passer une candidature en « refusée ». Job Watcher, lui, ne lit jamais vos e-mails.",
  "To start, create a key and paste it into your tool. It works for your account only: it can read your tracked applications and change their status, nothing else. Changing your password revokes it.":
    "Pour commencer, créez une clé et collez-la dans votre outil. Elle ne fonctionne que pour votre compte : elle permet de lire vos candidatures suivies et de changer leur statut, rien d’autre. Changer de mot de passe la révoque.",
  "No key yet.": "Aucune clé pour l’instant.",
  "Your new key": "Votre nouvelle clé",
  "Copy it now: it is never shown again.": "Copiez-la maintenant : elle ne sera plus affichée.",
  "Create key": "Créer une clé",
  "Replace key": "Remplacer la clé",
  "Revoke key": "Révoquer la clé",
  "Key copied.": "Clé copiée.",
  "Key revoked.": "Clé révoquée.",
  "Not used yet": "Pas encore utilisé",
  "Who uses the MCP server": "Qui utilise le serveur MCP",
  "Nobody has connected Claude yet.": "Personne n’a encore connecté Claude.",
  "Connector URL copied.": "URL du connecteur copiée.",
  "No active search uses a job board yet.": "Aucune recherche active n’utilise encore de site d’emploi.",
  "No active search uses a company career site yet.": "Aucune recherche active n’utilise encore de page carrières.",
  "Stalled": "Bloquée",
  "Not available": "Indisponible",
  "No searches": "Aucune recherche",
  "Starting": "Démarrage",
  "Monitoring": "Surveillance",
  "New offers in 24 h": "Nouvelles offres en 24 h",
  "Last offer found": "Dernière offre trouvée",
  "Sources healthy": "Sources en bonne santé",
  "Median alert time": "Délai médian d’alerte",
  "Get your first alert in three steps": "Votre première alerte en trois étapes",
  "Create a search: a keyword, a place and a contract.":
    "Créez une recherche : un mot-clé, un lieu et un contrat.",
  "Create a search": "Créer une recherche",
  "Connect Telegram so new offers reach your phone.":
    "Connectez Telegram pour recevoir les offres sur votre téléphone.",
  "Connect Telegram": "Connecter Telegram",
  "Done: your radar checks every minute and alerts you first.":
    "C’est prêt : le radar vérifie chaque minute et vous alerte en premier.",
  "THE LATEST ON YOUR RADAR": "LES DERNIÈRES OFFRES",
  "Opportunities": "Offres",
  "Search title, company…": "Titre, entreprise…",
  "All platforms": "Tous les sites",
  "Company career sites": "Sites carrières d’entreprises",
  "Select all": "Tout sélectionner",
  "Found: newest first": "Trouvées : plus récentes",
  "Published: newest first ↓": "Publiées : plus récentes ↓",
  "Published: oldest first ↑": "Publiées : plus anciennes ↑",
  "All discovered": "Toutes",
  "Alerted": "Alertées",
  "Waiting to send": "En attente d’envoi",
  "Opened, not applied": "Ouvertes, sans candidature",
  "Previously skipped": "Ignorées au départ",
  "Near misses": "Presque",
  "Delivery failed": "Échec d’envoi",
  "All history": "Tout l’historique",
  "Alert delivered": "Alerte envoyée",
  "Near miss · not alerted": "Presque · pas d’alerte",
  "Possible match": "Correspondance possible",
  "View & apply ↗": "Voir et postuler ↗",
  "✓ Applied": "✓ Candidature envoyée",
  "Undo": "Annuler",
  "Track application": "Suivre la candidature",
  "View progress": "Voir le suivi",
  "Relevant? Improve my search": "Pertinente ? Améliorer ma recherche",
  "No opportunities in this view yet": "Aucune offre dans cette vue",
  "Your next move is out there.": "Votre prochaine opportunité est là, quelque part.",
  "＋ Create your first search": "＋ Créer votre première recherche",
  "All sources and delivery stats": "Toutes les sources et statistiques d’envoi",
  "Every connection, last success, and alert timing":
    "Chaque source, dernier succès et délais d’alerte",
  "Sources": "Sources",
  "A clear view of what’s running": "Ce qui tourne en ce moment",
  "DISCOVERED JOBS": "OFFRES TROUVÉES",
  "ALERTS DELIVERED": "ALERTES ENVOYÉES",
  "DETECTION → DELIVERY · MEDIAN": "DÉTECTION → ENVOI · MÉDIANE",
  "ACTIVE SEARCHES": "RECHERCHES ACTIVES",
  "Across your saved searches": "Sur toutes vos recherches",
  "Independent checks for every source.": "Vérifications indépendantes par source.",
  "No working integration yet": "Pas encore d’intégration fonctionnelle",
  "Awaiting first scan": "Premier passage en attente",
  // Saved searches
  "TELL YOUR RADAR WHAT TO LOOK FOR": "DITES AU RADAR CE QU’IL DOIT CHERCHER",
  "Choose a keyword, a place, and a contract. We’ll keep watch.":
    "Choisissez un mot-clé, un lieu et un contrat. On surveille pour vous.",
  "Watching": "Surveillée",
  "Paused": "En pause",
  "Check all websites": "Vérifier tous les sites",
  "Pause": "Mettre en pause",
  "Resume": "Reprendre",
  "Telegram alerts": "Alertes Telegram",
  "New matches are sent to Telegram": "Les nouvelles offres sont envoyées sur Telegram",
  "New matches only appear on your radar": "Les nouvelles offres apparaissent seulement sur votre radar",
  "Telegram alerts on for this search.": "Alertes Telegram activées pour cette recherche.",
  "Telegram alerts off. New matches still appear on your radar.":
    "Alertes Telegram désactivées. Les nouvelles offres restent visibles sur votre radar.",
  "Telegram off for this search": "Telegram désactivé pour cette recherche",
  "Edit": "Modifier",
  "Remove": "Supprimer",
  "Hold to confirm": "Maintenir pour confirmer",
  "Hold the button to confirm.": "Maintenez le bouton pour confirmer.",
  "✓ Checked": "✓ Vérifiés",
  "✓ Check queued": "✓ Demande envoyée",
  "A focused search is a faster start.": "Une recherche ciblée, c’est un départ plus rapide.",
  // Search dialog
  "A NEW SIGNAL ON YOUR RADAR": "UN NOUVEAU SIGNAL SUR LE RADAR",
  "Edit search": "Modifier la recherche",
  "Start from:": "Partir de :",
  "Search name": "Nom de la recherche",
  "Websites": "Sites",
  "All working boards": "Tous les sites qui fonctionnent",
  "Contract": "Contrat",
  "Any contract": "Tout contrat",
  "Keyword": "Mot-clé",
  "Location": "Lieu",
  "Experience": "Expérience",
  "Any experience": "Toute expérience",
  "Entry level": "Débutant",
  "Experienced": "Confirmé",
  "Check every": "Vérifier toutes les",
  "Exclude keywords": "Mots à exclure",
  "(optional)": "(facultatif)",
  "Also match": "Correspond aussi à",
  "Start monitoring this search": "Lancer la surveillance de cette recherche",
  "Cancel": "Annuler",
  "Save search": "Enregistrer",
  "Find a company…": "Chercher une entreprise…",
  // Telegram, applications, bans, accounts
  "FROM DISCOVERY TO YOUR PHONE": "DE LA DÉTECTION À VOTRE TÉLÉPHONE",
  "Your next opportunity should find you.": "Votre prochaine offre doit vous trouver.",
  "Setup guide": "Guide d’installation",
  "BOT CONNECTION": "CONNEXION DU BOT",
  "Not connected yet": "Pas encore connecté",
  "Credentials configured": "Identifiants enregistrés",
  "Bot API token": "Jeton API du bot",
  "Telegram chat ID": "ID de discussion Telegram",
  "Save bot settings": "Enregistrer le bot",
  "Disconnect": "Déconnecter",
  "Send test message": "Envoyer un message test",
  "Retry failed alerts": "Renvoyer les alertes échouées",
  "WHAT REACHES YOU": "CE QUE VOUS RECEVEZ",
  "FROM APPLICATION TO YOUR NEXT CHAPTER": "DE LA CANDIDATURE AU NOUVEAU POSTE",
  "Your confirmed applications, with progress you control.":
    "Vos candidatures confirmées, avec un suivi que vous maîtrisez.",
  "Application tracker": "Suivi des candidatures",
  "Search role or company…": "Poste ou entreprise…",
  "All statuses": "Tous les statuts",
  "Previous": "Précédent",
  "Next": "Suivant",
  "‹ Previous": "‹ Précédent",
  "Next ›": "Suivant ›",
  "Published: any time": "Publiée : toutes dates",
  "Published: last 5 hours": "Publiée : moins de 5 h",
  "Published: last 24 hours": "Publiée : moins de 24 h",
  "Published: last week": "Publiée : moins d’une semaine",
  "Filter by date posted": "Filtrer par date de publication",
  "Did you apply?": "Avez-vous postulé ?",
  "Not yet": "Pas encore",
  "Ban recruiter": "Bloquer le recruteur",
  "Yes, I applied": "Oui, j’ai postulé",
  "Decide later": "Plus tard",
  "Track this application?": "Suivre cette candidature ?",
  "No, thanks": "Non, merci",
  "Yes, track it": "Oui, la suivre",
  "Company name": "Nom de l’entreprise",
  "No blocked recruiters.": "Aucun recruteur bloqué.",
  "Remove ban": "Débloquer",
  "Excluded from every search": "Exclu de toutes les recherches",
  "Account management": "Gestion des comptes",
  "Create account": "Créer le compte",
  "Sign in to Job Watcher": "Se connecter à Job Watcher",
  "Sign in": "Se connecter",
  "Create an account": "Créer un compte",
  "Username": "Nom d’utilisateur",
  "Change password": "Changer le mot de passe",
  "Current password": "Mot de passe actuel",
  "New password": "Nouveau mot de passe",
  "Update password": "Mettre à jour",
};
const FR_PATTERNS = [
  [/^(\d+) sources? watching( · last success (.+))?$/, (m) =>
    `${m[1]} source${m[1] === "1" ? "" : "s"} surveillée${m[1] === "1" ? "" : "s"}${m[2] ? ` · dernier succès ${fr(m[3])}` : ""}`],
  [/^(\d+)s ago$/, (m) => `il y a ${m[1]} s`],
  [/^(\d+)m ago$/, (m) => `il y a ${m[1]} min`],
  [/^(\d+)h ago$/, (m) => `il y a ${m[1]} h`],
  [/^Found (.+)$/, (m) => `Trouvée ${fr(m[1])}`],
  [/^Published (.+)$/, (m) => `Publiée ${m[1]}`],
  [/^(\d+) needs? attention$/, (m) => `${m[1]} à vérifier`],
  [/^(\d+)–(\d+) of (\d+)$/, (m) => `${m[1]}–${m[2]} sur ${m[3]}`],
  [/^(\d+) new$/, (m) => `${m[1]} nouvelle${m[1] === "1" ? "" : "s"}`],
  [/^(\d+) not available$/, (m) => `${m[1]} indisponible${m[1] === "1" ? "" : "s"}`],
  [/^(\d+) starting$/, (m) => `${m[1]} en démarrage`],
  [/^(\d+) active$/, (m) => `${m[1]} active${m[1] === "1" ? "" : "s"}`],
  [/^(\d+) selected$/, (m) => `${m[1]} sélectionnée${m[1] === "1" ? "" : "s"}`],
  [/^This search would have matched (\d+) offers? seen in the last (\d+) h( \((\d+) possible\))?\.$/,
    (m) => `Cette recherche aurait trouvé ${m[1]} offre${m[1] === "1" ? "" : "s"} vue${m[1] === "1" ? "" : "s"} ces ${m[2]} dernières heures${m[3] ? ` (${m[4]} possible${m[4] === "1" ? "" : "s"})` : ""}.`],
  [/^No offer seen in the last (\d+) h matches yet\. New boards and wider keywords can help\.$/,
    (m) => `Aucune offre vue ces ${m[1]} dernières heures ne correspond. D’autres sites ou des mots-clés plus larges peuvent aider.`],
];
const fr = (text) => {
  if (Object.hasOwn(FR, text)) return FR[text];
  for (const [pattern, render] of FR_PATTERNS) {
    const match = text.match(pattern);
    if (match) return render(match);
  }
  return null;
};
const languageKey = "jw-language";
// Default to the browser language; an explicit choice is remembered.
let language =
  localStorage.getItem(languageKey) ||
  ((navigator.language || "").toLowerCase().startsWith("fr") ? "fr" : "en");
const originals = new WeakMap();
const skip = (node) => node.parentElement?.closest('[translate="no"], script, style, code');
function translateNode(node) {
  if (node.nodeType === Node.TEXT_NODE) {
    if (skip(node)) return;
    const raw = node.nodeValue;
    const known = originals.get(node);
    // Use the English source when this node still shows our own translation.
    const source = known && raw === known.fr ? known.en : raw;
    const trimmed = source.trim();
    if (!trimmed) return;
    if (language === "fr") {
      const translated = fr(trimmed.replace(/\s+/g, " "));
      if (translated == null) return;
      const value = source.replace(trimmed, translated);
      originals.set(node, { en: source, fr: value });
      if (raw !== value) node.nodeValue = value;
    } else if (known && raw === known.fr && raw !== known.en) {
      // Writing an unchanged value still fires the observer, so only write changes.
      node.nodeValue = known.en;
    }
    return;
  }
  if (node.nodeType !== Node.ELEMENT_NODE || node.closest('[translate="no"]')) return;
  for (const attribute of ["placeholder", "aria-label", "title"]) {
    if (!node.hasAttribute(attribute)) continue;
    const store = `i18n${attribute.replace(/-./, (x) => x[1].toUpperCase())}`;
    const english = node.dataset[store] || node.getAttribute(attribute);
    const translated = fr(english);
    if (translated == null) continue;
    node.dataset[store] = english;
    node.setAttribute(attribute, language === "fr" ? translated : english);
  }
  for (const child of node.childNodes) translateNode(child);
}
function applyLanguage() {
  document.documentElement.lang = language;
  translateNode(document.body);
  const toggle = document.getElementById("language-toggle");
  if (toggle) {
    toggle.textContent = language === "fr" ? "English" : "Français";
    toggle.setAttribute("lang", language === "fr" ? "en" : "fr");
  }
}
new MutationObserver((records) => {
  for (const record of records) {
    if (record.type === "characterData") translateNode(record.target);
    for (const node of record.addedNodes) translateNode(node);
  }
}).observe(document.body, { childList: true, subtree: true, characterData: true });
document.getElementById("language-toggle").addEventListener("click", () => {
  language = language === "fr" ? "en" : "fr";
  localStorage.setItem(languageKey, language);
  applyLanguage();
});
applyLanguage();
