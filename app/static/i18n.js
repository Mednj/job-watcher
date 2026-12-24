// French/English switch. The markup and app.js stay in English; this layer
// translates visible interface text in place, including text rendered later.
// Offer content (titles, companies, search names) is marked translate="no".
const FR = {
  // Welcome page
  "Job Watcher home": "Accueil Job Watcher",
  "Be first to apply.": "Postulez en premier.",
  "Looking for a job in France? Job Watcher checks LinkedIn, HelloWork, Welcome to the Jungle and dozens of other sites for you. When an offer matches, it’s on your phone.":
    "Vous cherchez un emploi en France ? Job Watcher consulte pour vous LinkedIn, HelloWork, Welcome to the Jungle et des dizaines d’autres sites. Dès qu’une offre correspond, elle est sur votre téléphone.",
  "All you need is an email address.": "Une adresse e-mail suffit.",
  "The Job Watcher dashboard with a list of new offers": "Le tableau de bord Job Watcher avec une liste de nouvelles offres",
  "New": "Nouvelle",
  "Published 3 min ago": "Publiée il y a 3 min",
  "⚡ Published 3 min ago": "⚡ Publiée il y a 3 min",
  "Example": "Exemple",
  "View & apply": "Voir et postuler",
  "Not relevant": "Pas pertinent",
  "Drag the card, or tap it to see the alert.": "Déplacez la carte, ou touchez-la pour voir l’alerte.",
  "Set it up once. It keeps looking.": "Réglez-le une fois. Il continue de chercher.",
  "Say what you want": "Dites ce que vous voulez",
  "A keyword, a place and a contract. Common variants of a job title are matched too.":
    "Un mot-clé, un lieu et un contrat. Les variantes courantes d’un intitulé sont reconnues aussi.",
  "It checks the sites": "Il consulte les sites",
  "Most sites about every minute, LinkedIn about every 30 minutes, day and night.":
    "La plupart des sites environ chaque minute, LinkedIn environ toutes les 30 minutes, jour et nuit.",
  "Applied": "Candidature envoyée",
  "Interviewing": "Entretiens",
  "Offer received": "Offre reçue",
  "Apply, then keep track": "Postulez, puis suivez",
  "Each alert links straight to the offer. Your applications stay together in one list.":
    "Chaque alerte mène droit à l’offre. Vos candidatures restent réunies dans une seule liste.",
  "Good to know": "Bon à savoir",
  "Which sites does it check?": "Quels sites sont consultés ?",
  "And the career sites of these companies:": "Et les sites carrières de ces entreprises :",
  "Does it apply for me?": "Postule-t-il à ma place ?",
  "No. It finds the offers and tells you fast. You open the offer and apply on the original site.":
    "Non. Il trouve les offres et vous prévient vite. Vous ouvrez l’offre et postulez sur le site d’origine.",
  "Do I need Telegram?": "Faut-il Telegram ?",
  "Only to get alerts on your phone. Without it, your offers still appear on your dashboard.":
    "Seulement pour recevoir les alertes sur votre téléphone. Sans lui, vos offres apparaissent quand même sur votre tableau de bord.",
  "The offers on this page are examples, with invented companies.":
    "Les offres de cette page sont des exemples, avec des entreprises inventées.",
  "Close": "Fermer",
  // Menus and the radar line
  "Main navigation": "Navigation principale",
  "Radar": "Radar",
  "Searches": "Recherches",
  "Applications": "Suivi",
  "Telegram": "Telegram",
  "More": "Plus",
  "Fine-tune": "Réglages",
  "Admin": "Admin",
  "Priority companies": "Entreprises prioritaires",
  "Source performance": "Performance des sources",
  "Account menu": "Menu du compte",
  "Filters": "Filtres",
  "New in 24 h": "En 24 h",
  "Last offer": "Dernière offre",
  "Alert sent in": "Alerte en",
  "Working now:": "En marche :",
  "How dates and alerts work": "Comment lire les dates et les alertes",
  "The first scan sends your initial matches. Later scans alert only on new listings. Publication times are shown as reported by each platform. Publication sorting is approximate for relative/day-only dates; unknown dates appear last. Relative labels refer to the last source check.":
    "Le premier passage envoie vos premières correspondances. Les suivants n’alertent que sur les nouvelles offres. Les heures de publication sont celles indiquées par chaque site. Le tri par publication est approximatif quand le site ne donne qu’un jour ou un délai ; les dates inconnues sont en dernier. Les délais se rapportent à la dernière vérification du site.",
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
  "Job boards and company career sites checked day and night.": "Sites d’emploi et pages carrières vérifiés jour et nuit.",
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
  // Help texts and the getting started guide
  "Search discovered jobs": "Rechercher dans les offres",
  "Filter by platform": "Filtrer par site",
  "Sort offers by date": "Trier les offres par date",
  "★ Priority": "★ Prioritaire",
  "Try": "Essayez",
  ", or": ", ou",
  ". Use": ". Utilisez",
  "for a broader technology search. Choose one or more websites in the same search.": "pour une recherche technologique plus large. Choisissez un ou plusieurs sites dans la même recherche.",
  "Checks default to every 60 seconds. Requests to the same platform are spaced apart; cooldowns and multiple searches can increase the actual interval. LinkedIn runs on its own shared schedule (about every 30 minutes for all searches) to avoid being blocked.": "Par défaut, une vérification toutes les 60 secondes. Les requêtes vers un même site sont espacées ; les pauses et le nombre de recherches peuvent allonger ce délai. LinkedIn suit son propre rythme commun (environ toutes les 30 minutes pour toutes les recherches) pour éviter un blocage.",
  "All applications": "Toutes les candidatures",
  "Accepted": "Acceptée",
  "Rejected": "Refusée",
  "Withdrawn": "Retirée",
  "Search tracked applications": "Rechercher dans les candidatures",
  "Filter application status": "Filtrer par statut",
  "No notes yet.": "Pas encore de notes.",
  "Update progress": "Mettre à jour",
  "Only offers you confirmed as applied and explicitly added appear here.": "Seules les offres pour lesquelles vous avez confirmé une candidature et demandé un suivi apparaissent ici.",
  "JOB WATCHER · EXAMPLE ALERT": "JOB WATCHER · EXEMPLE D’ALERTE",
  "Each alert opens with how fresh the offer is, then the title, employer, location, contract, the search that matched it with its match tier, and a direct link.": "Chaque alerte commence par la fraîcheur de l’offre, puis l’intitulé, l’employeur, le lieu, le contrat, la recherche correspondante et un lien direct.",
  "New alerts are stored before sending and retried after temporary failures. They stay queued if Telegram is not configured. Network timeouts can occasionally cause a duplicate delivery.": "Les alertes sont enregistrées avant l’envoi et renvoyées après un échec passager. Elles restent en attente si Telegram n’est pas configuré. Une coupure réseau peut parfois provoquer un doublon.",
  "Offers from these employers are starred in the feed, jump the alert queue, and arrive as a starred Telegram alert that is pinned in your chat. Matching ignores case and accents.": "Les offres de ces employeurs sont marquées d’une étoile, passent en tête de la file d’alertes et sont épinglées dans votre conversation Telegram. Majuscules et accents sont ignorés.",
  "Add priority company": "Ajouter une entreprise prioritaire",
  "Starred, first in the alert queue, pinned in Telegram": "Étoile, première dans la file d’alertes, épinglée dans Telegram",
  "Start typing: Amazon, Worldline…": "Commencez à écrire : Amazon, Worldline…",
  "Block a company across all searches and platforms. Matching ignores case and accents. Remove a ban to allow its offers again.": "Bloquez une entreprise dans toutes les recherches et sur tous les sites. Majuscules et accents sont ignorés. Débloquez-la pour revoir ses offres.",
  "Connect Claude to your radar and ask in plain words: “What new DevOps offers came in today?”, “Which source finds the most internships?”, “Is everything healthy?”. Claude only reads your own searches and offers.": "Connectez Claude à votre radar et demandez simplement : « Quelles nouvelles offres DevOps aujourd’hui ? », « Quelle source trouve le plus de stages ? », « Tout fonctionne ? ». Claude ne lit que vos propres recherches et offres.",
  "CONNECT IN FOUR STEPS": "CONNEXION EN QUATRE ÉTAPES",
  "The MCP endpoint is not switched on for this server yet. Ask the administrator to set": "Le point d’accès MCP n’est pas encore activé sur ce serveur. Demandez à l’administrateur de définir",
  "In Claude (web, desktop or mobile), open": "Dans Claude (web, ordinateur ou mobile), ouvrez",
  "Connectors": "Connecteurs",
  "(under Customize or Settings) and choose": "(dans Personnaliser ou Paramètres) puis choisissez",
  "Add custom connector": "Ajouter un connecteur personnalisé",
  "Name it": "Nommez-le",
  "and paste the URL above.": "et collez l’URL ci-dessus.",
  "Select": "Sélectionnez",
  "Connect": "Connecter",
  ", then sign in with your Job Watcher account and choose": ", connectez-vous avec votre compte Job Watcher et choisissez",
  "Allow": "Autoriser",
  "In a new chat, turn the connector on and ask: “Show me today’s offers”.": "Dans une nouvelle conversation, activez le connecteur et demandez : « Montre-moi les offres du jour ».",
  "Claude never sees your password: it gets a revocable access token. Remove the connector in Claude to disconnect.": "Claude ne voit jamais votre mot de passe : il reçoit un accès révocable. Supprimez le connecteur dans Claude pour le déconnecter.",
  "YOUR CONNECTION": "VOTRE CONNEXION",
  "Once Claude reads your radar, its usage shows here.": "Dès que Claude lira votre radar, son utilisation s’affichera ici.",
  "TRY ASKING": "ESSAYEZ DE DEMANDER",
  "“List this week’s Java internships from LinkedIn.”": "« Liste les stages Java de la semaine sur LinkedIn. »",
  "“Which saved search found the most offers this month?”": "« Quelle recherche a trouvé le plus d’offres ce mois-ci ? »",
  "“Give me the details of the second offer.”": "« Donne-moi les détails de la deuxième offre. »",
  "“Is Job Watcher healthy right now?”": "« Job Watcher fonctionne-t-il bien en ce moment ? »",
  "Each board over the last 7 days: how many offers it brought, how fast they reached you, and whether it is failing now.": "Chaque site sur les 7 derniers jours : combien d’offres il a apportées, à quelle vitesse elles vous sont parvenues, et s’il est en panne.",
  "Board": "Site",
  "Offers / day": "Offres / jour",
  "Published → alert": "Publication → alerte",
  "Found → alert": "Trouvée → alerte",
  "Duplicates": "Doublons",
  "Last success": "Dernier succès",
  "Now": "État",
  "Offers count alerts queued, sent or failed (not the first-scan baseline or near misses). \"Published → alert\" uses only offers whose board gave a precise publication time; the count is in brackets. Medians, so one slow night does not dominate. Duplicates are copies of an offer already alerted from another board.": "Sont comptées les alertes en attente, envoyées ou échouées (ni le premier passage, ni les offres presque correspondantes). « Publication → alerte » n’utilise que les offres dont le site donne une heure précise ; leur nombre est entre parenthèses. Ce sont des médianes. Les doublons sont des copies d’une offre déjà alertée depuis un autre site.",
  "Choose individual employers. France and your search criteria still apply. Some sites may restrict access.": "Choisissez des employeurs précis. La France et vos critères s’appliquent toujours. Certains sites peuvent limiter l’accès.",
  "Find a company": "Chercher une entreprise",
  "JobTeaser — experimental browser session": "JobTeaser — expérimental",
  "New sources inspect a limited result window. APEC, Glassdoor, Indeed and Monster have no working integration yet, so they are hidden here and shown in grey on the radar.": "Les nouvelles sources lisent un nombre limité de résultats. APEC, Glassdoor, Indeed et Monster ne fonctionnent pas encore : ils sont masqués ici.",
  "Keyword terms must appear in the job title. IT matches a broader technology vocabulary.": "Les mots-clés doivent figurer dans l’intitulé. IT couvre un vocabulaire technologique plus large.",
  "LinkedIn ignores this interval. To avoid being blocked, the app checks LinkedIn on its own schedule: one shared query for every search, about every 30 minutes, then sorts the offers into each search. A full 24-hour re-check runs every 2 hours so nothing is missed.": "LinkedIn n’utilise pas ce délai. Pour éviter un blocage, l’application le consulte à son propre rythme : une requête commune à toutes les recherches, environ toutes les 30 minutes, puis les offres sont réparties. Une vérification complète des dernières 24 heures a lieu toutes les 2 heures.",
  "Comma-separated. Matches in the title, employer, or location are excluded.": "Séparés par des virgules. Une offre est exclue si l’un d’eux figure dans l’intitulé, l’employeur ou le lieu.",
  "Comma-separated. A title containing any of these terms counts as a full match. Common variants (engineer/ingénieur, plurals, H/F) are already recognized.": "Séparés par des virgules. Un intitulé qui contient l’un de ces termes compte comme une correspondance. Les variantes courantes (engineer/ingénieur, pluriels, H/F) sont déjà reconnues.",
  "LinkedIn uses French contract names as search keywords. Exact contract filtering is available on HelloWork.": "LinkedIn utilise le nom du contrat comme mot-clé. Le filtre exact par contrat existe sur HelloWork.",
  "LinkedIn searches use French contract names as keywords; exact contract filtering is available on HelloWork.": "LinkedIn utilise le nom du contrat comme mot-clé. Le filtre exact par contrat existe sur HelloWork.",
  "HelloWork applies native contract filters. Experience categories use the platform’s own filters.": "HelloWork applique ses propres filtres de contrat et d’expérience.",
  "The first successful scan sends matching listings to Telegram. Listings already discovered by another search are not sent twice.": "Le premier passage réussi envoie les offres correspondantes sur Telegram. Une offre déjà trouvée par une autre recherche n’est pas envoyée deux fois.",
  "Token saved · leave blank to keep it": "Jeton enregistré · laissez vide pour le garder",
  "Got it": "Compris",
  "GETTING STARTED": "PREMIERS PAS",
  "STEP 1 OF 3 · ALERTS": "ÉTAPE 1 SUR 3 · ALERTES",
  "STEP 2 OF 3 · YOUR RADAR": "ÉTAPE 2 SUR 3 · VOTRE RADAR",
  "STEP 3 OF 3 · OPTIONAL": "ÉTAPE 3 SUR 3 · FACULTATIF",
  "ALL DONE": "TERMINÉ",
  "Job Watcher checks job boards and company career sites every minute and sends new offers to your phone, so you can apply first.": "Job Watcher consulte les sites d’emploi et les pages carrières et envoie les nouvelles offres sur votre téléphone, pour postuler en premier.",
  "This short guide takes about three minutes:": "Ce petit guide prend environ trois minutes :",
  ": create your own bot and connect it.": ": créez votre propre bot et connectez-le.",
  "Your first search": "Votre première recherche",
  ": a keyword, a place and a contract.": ": un mot-clé, un lieu et un contrat.",
  "Claude (optional)": "Claude (facultatif)",
  ": ask questions about your offers.": ": posez des questions sur vos offres.",
  "You can skip any step and reopen this guide from the sidebar.": "Vous pouvez passer une étape et rouvrir ce guide depuis le menu.",
  "✓ Telegram is connected for this account. You can go to the next step.": "✓ Telegram est connecté pour ce compte. Vous pouvez passer à la suite.",
  "In Telegram, open": "Dans Telegram, ouvrez",
  ", send": ", envoyez",
  ", then choose a name and a username that ends in": ", puis choisissez un nom et un nom d’utilisateur qui se termine par",
  "BotFather replies with a token that looks like": "BotFather répond avec un jeton qui ressemble à",
  ". Paste it here:": ". Collez-le ici :",
  "Bot token": "Jeton du bot",
  "Open your new bot": "Ouvrez votre nouveau bot",
  "and press": "et appuyez sur",
  "Start": "Démarrer",
  ". Then come back and select": ". Revenez ensuite et sélectionnez",
  "Chat ID (filled for you)": "ID de discussion (rempli pour vous)",
  "✓ You already have a saved search. Add more any time from Saved searches.": "✓ Vous avez déjà une recherche. Ajoutez-en d’autres quand vous voulez depuis Recherches.",
  "A search tells the radar what to look for. A few tips:": "Une recherche dit au radar quoi chercher. Quelques conseils :",
  ": a job family such as": ": une famille de métiers comme",
  "or": "ou",
  ". Common equivalents (SRE, Spring…) are matched for you.": ". Les équivalents courants (SRE, Spring…) sont reconnus.",
  "Place": "Lieu",
  ": a city or": ": une ville ou",
  ": internship, alternance, CDI…": ": stage, alternance, CDI…",
  ": keep all the job boards on, and add company career sites you care about.": ": gardez tous les sites d’emploi et ajoutez les entreprises qui vous intéressent.",
  "Optional.": "Facultatif.",
  "Connect Claude to Job Watcher and ask questions such as “What new DevOps offers came in today?” or “Which board finds the most internships?”.": "Connectez Claude à Job Watcher et posez des questions comme « Quelles nouvelles offres DevOps aujourd’hui ? » ou « Quel site trouve le plus de stages ? ».",
  "In Claude, open": "Dans Claude, ouvrez",
  "Paste": "Collez",
  "and select": "et sélectionnez",
  "Sign in with your Job Watcher account and choose": "Connectez-vous avec votre compte Job Watcher et choisissez",
  "You’re set. Here is where you stand:": "C’est prêt. Voici où vous en êtes :",
  "Star employers in": "Ajoutez une étoile aux employeurs dans",
  "to have their offers pinned, and block recruiters you never want to see.": "pour épingler leurs offres, et bloquez les recruteurs que vous ne voulez pas voir.",
  "Each account has private searches, opportunities, and notification settings.": "Chaque compte a ses propres recherches, offres et réglages d’alerte.",
  "You can confirm now or leave this popup open and answer after submitting your application.": "Vous pouvez confirmer maintenant, ou laisser cette fenêtre ouverte et répondre après avoir postulé.",
  "Add it to My applications to keep track of interviews, offers, and decisions.": "Ajoutez-la à Mes candidatures pour suivre entretiens, offres et décisions.",
  "Application date": "Date de candidature",
  "Application date (optional)": "Date de candidature (facultatif)",
  "Leave blank if you don’t know when you applied.": "Laissez vide si vous ne savez plus quand vous avez postulé.",
  "Application progress": "Suivi de la candidature",
  "Current status": "Statut actuel",
  "Notes": "Notes",
  "Save progress": "Enregistrer le suivi",
  "Change history (latest 100)": "Historique (100 derniers)",
  "Removing keeps the offer marked Applied. Adding it again restores its saved progress and notes.": "L’offre reste marquée comme envoyée. L’ajouter à nouveau restaure son suivi et ses notes.",
  "Remove from tracker": "Retirer du suivi",
};
const FR_PATTERNS = [
  [/^(\d+) waiting · (\d+) failed$/, (m) => `${m[1]} en attente · ${m[2]} en échec`],
  [/^(\d+) delivered · (\d+) waiting · (\d+) failed\. Send a test to verify the connection\.$/, (m) =>
    `${m[1]} envoyées · ${m[2]} en attente · ${m[3]} en échec. Envoyez un test pour vérifier la connexion.`],
  [/^All-time P95 (.+) · (\d+) over 5m$/, (m) => `95 % en moins de ${m[1]} · ${m[2]} au-delà de 5 min`],
  [/^(\d+) active search(?:es)? · Last success (.+)$/, (m) =>
    `${m[1]} recherche${m[1] === "1" ? "" : "s"} active${m[1] === "1" ? "" : "s"} · dernier succès ${fr(m[2]) || m[2]}`],
  [/^(\d+) websites · (\d+) company career sites$/, (m) =>
    `${m[1]} sites, dont ${m[2]} site${m[2] === "0" || m[2] === "1" ? "" : "s"} carrières`],
  [/^· (.+) · (.+) · Every (\d+)s( \(LinkedIn: shared schedule\))?$/, (m) =>
    `· ${m[1]} · ${fr(m[2]) || m[2]} · toutes les ${m[3]} s${m[4] ? " (LinkedIn : rythme commun)" : ""}`],
  [/^· (Watching|Paused|Needs attention|First scan pending)$/, (m) =>
    `· ${m[1] === "First scan pending" ? "Premier passage en attente" : fr(m[1])}`],
  [/^Last success: (.+) · (\d+) matches · (\d+) new alerts(?: · (.+)s scan)?$/, (m) =>
    `Dernier succès : ${m[1]} · ${m[2]} correspondance${m[2] > 1 ? "s" : ""} · ${m[3]} nouvelle${m[3] > 1 ? "s" : ""} alerte${m[3] > 1 ? "s" : ""}${m[4] ? ` · ${m[4]} s` : ""}`],
  [/^Next eligible check: (.+)$/, (m) => `Prochaine vérification : ${m[1]}`],
  [/^(.+) · Applied: (.+)$/, (m) => `${m[1]} · Candidature : ${m[2] === "Date not set" ? "date non renseignée" : m[2]}`],
  [/^Updated (\d.+)$/, (m) => `Mis à jour ${m[1]}`],
  [/^\+(\d+) more$/, (m) => `+${m[1]} autres`],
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
  for (const attribute of ["placeholder", "aria-label", "title", "alt"]) {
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
  for (const toggle of document.querySelectorAll("[data-language-toggle]")) {
    (toggle.querySelector("span") || toggle).textContent = language === "fr" ? "English" : "Français";
    toggle.setAttribute("lang", language === "fr" ? "en" : "fr");
  }
  document.title = language === "fr" ? "Job Watcher · Postulez en premier" : "Job Watcher · Be first to apply";
  document.dispatchEvent(new Event("jw-look"));
}
new MutationObserver((records) => {
  for (const record of records) {
    if (record.type === "characterData") translateNode(record.target);
    for (const node of record.addedNodes) translateNode(node);
  }
}).observe(document.body, { childList: true, subtree: true, characterData: true });
for (const toggle of document.querySelectorAll("[data-language-toggle]"))
  toggle.addEventListener("click", () => {
    language = language === "fr" ? "en" : "fr";
    localStorage.setItem(languageKey, language);
    applyLanguage();
  });
applyLanguage();
