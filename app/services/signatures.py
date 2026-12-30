import re
from dataclasses import dataclass
from typing import Literal

from app.models.store import DetectedApp

AppCategory = Literal[
    "email_sms",
    "reviews",
    "analytics_pixel",
    "subscriptions",
    "customer_support",
    "loyalty_referrals",
    "page_builder",
    "upsell_conversion",
    "payments_bnpl",
    "storefront_framework",
]


@dataclass(frozen=True, slots=True)
class AppSignature:
    name: str
    slug: str
    category: AppCategory
    high_patterns: tuple[str, ...]
    medium_patterns: tuple[str, ...] = ()


APP_SIGNATURES: tuple[AppSignature, ...] = (
    # Email & SMS marketing
    AppSignature(
        "Klaviyo",
        "klaviyo",
        "email_sms",
        ("static.klaviyo.com", "a.klaviyo.com", "klaviyo.js"),
        ("_learnq", "klaviyo"),
    ),
    AppSignature(
        "Attentive",
        "attentive",
        "email_sms",
        ("cdn.attn.tv", "attn.tv/tag"),
        ("attentive-creative",),
    ),
    AppSignature(
        "Omnisend",
        "omnisend",
        "email_sms",
        ("omnisnippet1.com", "omnisendlink.com"),
        ("window.omnisend",),
    ),
    AppSignature(
        "Postscript",
        "postscript",
        "email_sms",
        ("sdk.postscript.io",),
        ("postscript-sms",),
    ),
    AppSignature(
        "Mailchimp",
        "mailchimp",
        "email_sms",
        ("chimpstatic.com", "list-manage.com/subscribe"),
    ),
    AppSignature(
        "Privy",
        "privy",
        "email_sms",
        ("widget.privy.com",),
    ),
    # Reviews & UGC
    AppSignature(
        "Judge.me",
        "judgeme",
        "reviews",
        ("cdn.judge.me", "judge.me/shopify"),
        ("jdgm-widget",),
    ),
    AppSignature(
        "Yotpo",
        "yotpo",
        "reviews",
        ("staticw2.yotpo.com", "cdn-widgetsrepository.yotpo.com"),
        ("yotpo-main-widget",),
    ),
    AppSignature(
        "Loox",
        "loox",
        "reviews",
        ("loox.io/widget", "loox.io/reviews"),
        ("looxreviews",),
    ),
    AppSignature(
        "Okendo",
        "okendo",
        "reviews",
        ("cdn-static.okendo.io", "okendo-reviews"),
    ),
    AppSignature(
        "Stamped.io",
        "stamped",
        "reviews",
        ("cdn1.stamped.io", "stamped.io/files/widget"),
        ("stamped-main-widget",),
    ),
    AppSignature(
        "Trustpilot",
        "trustpilot",
        "reviews",
        ("widget.trustpilot.com",),
    ),
    # Analytics & ad pixels
    AppSignature(
        "Meta Pixel",
        "meta-pixel",
        "analytics_pixel",
        ("connect.facebook.net/en_us/fbevents.js", "connect.facebook.net/signals"),
        ("fbq('init'", 'fbq("init"'),
    ),
    AppSignature(
        "TikTok Pixel",
        "tiktok-pixel",
        "analytics_pixel",
        ("analytics.tiktok.com/i18n/pixel",),
        ("ttq.load(",),
    ),
    AppSignature(
        "Google Tag Manager / GA4",
        "google-tag-manager",
        "analytics_pixel",
        ("googletagmanager.com/gtm.js", "googletagmanager.com/gtag/js"),
    ),
    AppSignature(
        "Pinterest Tag",
        "pinterest-tag",
        "analytics_pixel",
        ("s.pinimg.com/ct/core.js",),
        ("pintrk('load'", 'pintrk("load"'),
    ),
    AppSignature(
        "Snapchat Pixel",
        "snapchat-pixel",
        "analytics_pixel",
        ("sc-static.net/scevent.min.js",),
        ("snaptr('init'", 'snaptr("init"'),
    ),
    AppSignature(
        "Triple Whale",
        "triple-whale",
        "analytics_pixel",
        ("api.config-security.com/event", "triplewhale"),
        ("triplepixel",),
    ),
    AppSignature(
        "Elevar",
        "elevar",
        "analytics_pixel",
        ("getelevar.com",),
    ),
    AppSignature(
        "Hotjar",
        "hotjar",
        "analytics_pixel",
        ("static.hotjar.com",),
    ),
    AppSignature(
        "Microsoft Clarity",
        "microsoft-clarity",
        "analytics_pixel",
        ("clarity.ms/tag/",),
    ),
    # Subscriptions
    AppSignature(
        "Recharge",
        "recharge",
        "subscriptions",
        ("static.rechargecdn.com", "rechargepayments.com"),
        ("rc_widget",),
    ),
    AppSignature(
        "Skio",
        "skio",
        "subscriptions",
        ("skio.com", "skio-plan-picker"),
    ),
    AppSignature(
        "Seal Subscriptions",
        "seal-subscriptions",
        "subscriptions",
        ("sealsubscriptions.com",),
    ),
    AppSignature(
        "Bold Subscriptions",
        "bold-subscriptions",
        "subscriptions",
        ("sub.boldapps.net", "boldapps.net/recurring"),
    ),
    # Support & chat
    AppSignature(
        "Gorgias",
        "gorgias",
        "customer_support",
        ("config.gorgias.chat", "gorgias-chat-bundle"),
        ("gorgiaschat",),
    ),
    AppSignature(
        "Intercom",
        "intercom",
        "customer_support",
        ("widget.intercom.io",),
    ),
    AppSignature(
        "Zendesk",
        "zendesk",
        "customer_support",
        ("static.zdassets.com", "ekr.zdassets.com"),
    ),
    AppSignature(
        "Tidio",
        "tidio",
        "customer_support",
        ("code.tidio.co",),
    ),
    AppSignature(
        "Crisp",
        "crisp",
        "customer_support",
        ("client.crisp.chat",),
    ),
    # Loyalty & referrals
    AppSignature(
        "Smile.io",
        "smile-io",
        "loyalty_referrals",
        ("js.smile.io", "cdn.smile.io"),
        ("smile-shopify-init",),
    ),
    AppSignature(
        "LoyaltyLion",
        "loyaltylion",
        "loyalty_referrals",
        ("sdk.loyaltylion.net",),
    ),
    # Page builders & upsells
    AppSignature(
        "PageFly",
        "pagefly",
        "page_builder",
        ("cdn.pagefly.io",),
        ("data-pf-type",),
    ),
    AppSignature(
        "Shogun",
        "shogun",
        "page_builder",
        ("cdn.getshogun.com",),
        ("shogun-root",),
    ),
    AppSignature(
        "GemPages",
        "gempages",
        "page_builder",
        ("d1um8515vdn9kb.cloudfront.net", "gempages.net"),
    ),
    AppSignature(
        "Rebuy",
        "rebuy",
        "upsell_conversion",
        ("cdn.rebuyengine.com",),
        ("rebuy-widget",),
    ),
    # Payments & BNPL
    AppSignature(
        "Shop Pay",
        "shop-pay",
        "payments_bnpl",
        ("shopify-payment-button", "shop.app/pay"),
        ("shop_pay",),
    ),
    AppSignature(
        "Klarna",
        "klarna",
        "payments_bnpl",
        ("x.klarnacdn.net", "js.klarna.com"),
    ),
    AppSignature(
        "Afterpay",
        "afterpay",
        "payments_bnpl",
        ("js.afterpay.com", "static.afterpay.com"),
        ("afterpay-placement",),
    ),
    # Headless storefront frameworks
    AppSignature(
        "Shopify Hydrogen",
        "shopify-hydrogen",
        "storefront_framework",
        ("hydrogen-shopify", "__remixcontext"),
        ("cdn.shopify.com/oxygen",),
    ),
    AppSignature(
        "Next.js Commerce",
        "nextjs-commerce",
        "storefront_framework",
        ("/_next/static/", "__next_data__"),
    ),
    AppSignature(
        "Nuxt",
        "nuxt",
        "storefront_framework",
        ("/_nuxt/", "__nuxt__"),
    ),
)

_WHITESPACE_RE = re.compile(r"\s+")


def detect_apps(html: str) -> list[DetectedApp]:
    """Detect known Shopify apps, pixels, and integrations from storefront HTML."""
    haystack = _WHITESPACE_RE.sub(" ", html).lower()
    detected: list[DetectedApp] = []

    for sig in APP_SIGNATURES:
        matched_high = next((p for p in sig.high_patterns if p.lower() in haystack), None)
        if matched_high:
            detected.append(
                DetectedApp(
                    name=sig.name,
                    slug=sig.slug,
                    category=sig.category,
                    confidence="high",
                    evidence=matched_high,
                )
            )
            continue

        matched_medium = next((p for p in sig.medium_patterns if p.lower() in haystack), None)
        if matched_medium:
            detected.append(
                DetectedApp(
                    name=sig.name,
                    slug=sig.slug,
                    category=sig.category,
                    confidence="medium",
                    evidence=matched_medium,
                )
            )

    return detected
