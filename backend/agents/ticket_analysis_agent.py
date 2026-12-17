import re


class TicketAnalysisAgent:
    """Classifies support tickets, determines priority, and extracts entities/symptoms."""

    CANONICAL_CATEGORIES = (
        "Account Access",
        "Hardware Issue",
        "Network Issue",
        "Software Issue",
        "Website Performance",
        "General Support",
    )

    # Weighted rules: phrases/strong terms (weight 2), moderate terms (weight 1)
    CATEGORY_RULES = {
        "Account Access": {
            "strong": [
                "reset password",
                "forgot password",
                "cannot login",
                "can't login",
                "unable to login",
                "unable to sign in",
                "cannot sign in",
                "account locked",
                "locked out",
                "access denied",
                "invalid credentials",
                "wrong password",
                "password is not accepted",
                "two factor",
                "multi factor",
                "2fa",
                "mfa",
                "sso",
                "login",
                "signin",
                "password",
                "username",
                "credential",
                "credentials",
                "authentication",
                "otp",
            ],
            "moderate": [
                "account",
                "logout",
                "locked",
                "sign in",
                "log in",
                "permission",
                "unauthorized",
            ],
        },
        "Hardware Issue": {
            "strong": [
                "battery drains",
                "not charging",
                "paper jam",
                "paper gets stuck",
                "screen flickers",
                "fan noise",
                "runs loudly",
                "heats up",
                "overheating",
                "overheat",
                "keyboard",
                "mouse",
                "printer",
                "monitor",
                "laptop",
                "battery",
                "touchpad",
                "trackpad",
                "charger",
                "charging",
                "webcam",
                "speaker",
                "headphones",
                "bluetooth",
                "usb",
                "motherboard",
                "ssd",
                "hdd",
            ],
            "moderate": [
                "hardware",
                "fan",
                "screen",
                "disk",
                "broken",
                "damaged",
                "power",
                "device",
            ],
        },
        "Network Issue": {
            "strong": [
                "no internet",
                "keeps disconnecting",
                "drops frequently",
                "wifi",
                "wi-fi",
                "ethernet",
                "router",
                "vpn",
                "dns",
                "ip address",
                "packet loss",
                "ssid",
                "proxy",
                "network",
                "internet",
                "connectivity",
                "wireless",
                "disconnect",
                "disconnects",
                "disconnected",
                "disconnecting",
            ],
            "moderate": [
                "connection",
                "offline",
                "signal",
                "bandwidth",
                "lan",
                "gateway",
            ],
        },
        "Software Issue": {
            "strong": [
                "installation failed",
                "failed to install",
                "unable to install",
                "setup failed",
                "keeps failing",
                "keeps crashing",
                "missing dll",
                "driver update",
                "software",
                "install",
                "installing",
                "installation",
                "installer",
                "uninstall",
                "application",
                "program",
                "crash",
                "crashes",
                "crashing",
                "driver",
                "compile",
                "compiler",
                "outlook",
                "excel",
                "office",
                "license",
            ],
            "moderate": [
                "app",
                "setup",
                "update",
                "error",
                "bug",
                "freeze",
                "freezing",
            ],
        },
        "Website Performance": {
            "strong": [
                "website loading",
                "website is loading",
                "webpage takes",
                "page takes too long",
                "slow to load",
                "high latency",
                "504 gateway",
                "502 bad gateway",
                "website",
                "webpage",
                "browser",
                "loading",
                "lagging",
                "timeout",
                "performance",
            ],
            "moderate": [
                "slow",
                "lag",
                "page",
                "server",
                "response",
                "portal",
                "http",
                "https",
                "url",
            ],
        },
    }

    KNOWN_ENTITIES = {
        "laptop", "desktop", "keyboard", "mouse", "printer", "monitor", "screen",
        "battery", "charger", "fan", "usb", "webcam", "speaker", "headphones",
        "bluetooth", "wifi", "router", "vpn", "ethernet", "dns", "proxy",
        "browser", "website", "webpage", "portal", "server", "outlook", "excel",
        "office", "windows", "macos", "linux", "driver", "installer", "account",
        "password", "username", "otp", "2fa", "mfa", "sso", "email",
    }

    SYMPTOM_PHRASES = [
        "not working", "cannot login", "unable to login", "account locked",
        "password not accepted", "drains quickly", "not charging", "overheating",
        "runs loudly", "screen flickers", "keeps disconnecting", "drops frequently",
        "no internet", "installation failed", "keeps failing", "keeps crashing",
        "loading slowly", "takes too long", "freezes", "paper jam", "paper gets stuck",
        "access denied", "timeout", "blue screen",
    ]

    GENERIC_CATEGORIES = {"other", "general", "general support", "technical support", ""}

    STOP_WORDS = {
        "the", "this", "that", "with", "from", "have", "when", "what",
        "where", "which", "while", "during", "after", "before", "into",
        "there", "their", "about", "very", "simple", "cannot", "unable",
        "keeps", "even", "also", "then", "than", "just", "only", "been",
        "being", "does", "doesn", "didn", "will", "would", "could", "should",
    }

    def _determine_priority(self, normalized_text: str):
        """Determine priority in {Low, Medium, High, Critical} with explanation."""
        critical_phrases = [
            "emergency",
            "completely down",
            "system down",
            "campus wide",
            "campus-wide",
            "all users",
            "outage",
            "production down",
            "business stopped",
            "data loss",
            "security breach",
            "ransomware",
            "cannot boot",
        ]
        high_phrases = [
            "urgent",
            "critical",
            "cannot work",
            "unable to work",
            "locked out",
            "blocked",
            "deadline",
            "exam",
            "not working",
            "completely unresponsive",
        ]
        low_phrases = [
            "how to",
            "question",
            "minor",
            "cosmetic",
            "feature request",
            "when convenient",
            "general inquiry",
            "guidance",
        ]

        for phrase in critical_phrases:
            if phrase in normalized_text:
                return "Critical", f"Matched critical urgency indicator: '{phrase}'."

        for phrase in high_phrases:
            if phrase in normalized_text:
                return "High", f"Matched high urgency indicator: '{phrase}'."

        for phrase in low_phrases:
            if phrase in normalized_text:
                return "Low", f"Matched low urgency indicator: '{phrase}'."

        return "Medium", "Standard operational priority assigned (no critical or low-urgency overrides)."

    def analyze_ticket(
        self,
        title: str,
        description: str,
        provided_category: str = None,
    ):
        raw_text = f"{title or ''} {description or ''}".lower()
        # Keep hyphenated terms like wi-fi and 2fa intact alongside plain words
        spaced_text = re.sub(r"[^a-z0-9\s\-]", " ", raw_text)
        spaced_text = re.sub(r"\s+", " ", spaced_text).strip()
        plain_text = spaced_text.replace("-", " ")
        words = set(plain_text.split()) | set(spaced_text.split())

        # STEP 1: Calculate weighted category scores
        category_scores = {}
        matched_signals = {}

        for category, tiers in self.CATEGORY_RULES.items():
            score = 0
            hits = []

            for keyword in tiers["strong"]:
                matched = (
                    (keyword in spaced_text or keyword in plain_text)
                    if " " in keyword or "-" in keyword
                    else (keyword in words)
                )
                if matched:
                    score += 2
                    hits.append(keyword)

            for keyword in tiers["moderate"]:
                matched = (
                    (keyword in spaced_text or keyword in plain_text)
                    if " " in keyword or "-" in keyword
                    else (keyword in words)
                )
                if matched:
                    score += 1
                    hits.append(keyword)

            category_scores[category] = score
            matched_signals[category] = hits

        # STEP 2: Determine best detected category
        sorted_categories = sorted(
            category_scores.items(),
            key=lambda item: item[1],
            reverse=True,
        )
        detected_category, highest_score = sorted_categories[0]
        second_score = sorted_categories[1][1] if len(sorted_categories) > 1 else 0

        if highest_score == 0:
            detected_category = "General Support"

        # STEP 3: Decide whether to override or preserve user-provided category
        selected_category = (
            provided_category.strip()
            if provided_category and provided_category.strip()
            else None
        )
        selected_lower = selected_category.lower() if selected_category else ""

        canonical_map = {c.lower(): c for c in self.CANONICAL_CATEGORIES}

        if not selected_category or selected_lower in self.GENERIC_CATEGORIES:
            final_category = detected_category if highest_score > 0 else "General Support"
            if selected_category and selected_lower != final_category.lower():
                correction_reason = (
                    f"Generic category '{selected_category}' refined to '{final_category}' "
                    f"based on ticket signals ({', '.join(matched_signals.get(final_category, [])[:4]) or 'default'})."
                )
            else:
                correction_reason = f"Classified as '{final_category}'."
        else:
            canonical_selected = canonical_map.get(selected_lower, selected_category)
            selected_score = category_scores.get(canonical_selected, 0)
            margin = highest_score - selected_score

            # Override a meaningful user category only with strong, unambiguous evidence
            confident_override = (
                highest_score >= 3
                and canonical_selected.lower() != detected_category.lower()
                and (selected_score == 0 or margin >= 2)
            )
            if confident_override:
                final_category = detected_category
                correction_reason = (
                    f"Selected category '{selected_category}' was updated to '{final_category}' "
                    f"(confidence score {highest_score} vs {selected_score}; "
                    f"signals: {', '.join(matched_signals.get(final_category, [])[:4])})."
                )
            else:
                final_category = canonical_selected
                if canonical_selected.lower() != detected_category.lower() and highest_score > 0:
                    correction_reason = (
                        f"Preserved user-selected category '{final_category}' because automated "
                        f"evidence for '{detected_category}' (score {highest_score}) was not strongly conclusive."
                    )
                else:
                    correction_reason = "User-selected category aligns with ticket analysis."

        category_corrected = (
            selected_category is not None
            and selected_category.lower() != final_category.lower()
        )

        # STEP 4: Priority & entities/symptoms
        priority, priority_reason = self._determine_priority(plain_text)

        entities = [
            token for token in dict.fromkeys(plain_text.split())
            if token in self.KNOWN_ENTITIES
        ]
        symptoms = [
            phrase for phrase in self.SYMPTOM_PHRASES
            if phrase in plain_text
        ]

        keywords_found = []
        for word in plain_text.split():
            if (
                len(word) > 3
                and word not in self.STOP_WORDS
                and word not in keywords_found
            ):
                keywords_found.append(word)

        return {
            "category": final_category,
            "provided_category": selected_category,
            "detected_category": detected_category,
            "category_corrected": category_corrected,
            "category_correction_reason": correction_reason,
            "category_scores": category_scores,
            "matched_signals": matched_signals.get(final_category, []),
            "priority": priority,
            "priority_reason": priority_reason,
            "entities": entities[:10],
            "symptoms": symptoms[:8],
            "keywords": keywords_found[:10],
            "analyzed": True,
        }
