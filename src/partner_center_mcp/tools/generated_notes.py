"""Partner Center specifics for the common generated.py registrar (see its hook list)."""
import re

from .generated_ops import OPS

UNTESTED = True  # no live account has called any generated tool

# Never returned by any tool except the secret tools below. "continuationtoken" (paging) is not a secret.
DROP_FIELDS = ("password", "passwordprofile", "secret", "client_secret", "clientsecret", "access_token", "accesstoken",
               "refresh_token", "refreshtoken", "id_token", "apikey", "api_key", "credential", "credentials", "authorization")
DROP_PATTERN = r"password|passwd|secret|(?<!continuation)token|api_?key|credential|private_?key"

# Paging: size + MS-ContinuationToken header (links.next.headers of the previous answer), or top/skip, or size/offset.
PAGING_PARAMS = (("size", "ms_continuation_token"), ("size", "offset"), ("top", "skip"))

# A POST that only queries (inventory, validation, eligibility, status lookups) is sent as a read.
READ_POST_KWARGS = {"read_only": True}

_LEAD = "Returns a password / secret in plain text."
SECRET_TOOLS = {
    "csp_create_a_customer_for_an_indirect_reseller":
        "The answer repeats the new customer's admin user name and password (userCredentials) in plain text.",
    "csp_create_user_accounts_for_a_customer":
        "The answer repeats the new user's temporary password (passwordProfile.password) in plain text.",
    "csp_get_activation_link_by_order_line_item":
        "Returns a subscription activation link; anyone holding the link can activate the subscription.",
    "csp_get_a_partner_s_validation_codes":
        "Returns the partner's Government Community Cloud validation codes in plain text.",
}

_DELETES = {
    "csp_delete_a_configuration_policy_for_the_specified_customer":
        "Deletes the customer's device configuration policy; devices lose it. Cannot be undone here; create a new policy to restore.",
    "csp_delete_a_customer_account_from_the_integration_sandbox":
        "Deletes a customer tenant in the integration sandbox only. Cannot be undone.",
    "csp_delete_a_device_for_the_specified_customer":
        "Deletes one device from a device batch. Cannot be undone here; upload the device again to restore.",
    "csp_delete_a_self_serve_policy":
        "Deletes a self-serve policy; the customers it covered lose it. Cannot be undone here; create it again to restore.",
    "csp_delete_indirect_reseller_in_sandbox":
        "Deletes an indirect reseller in the integration sandbox only. Cannot be undone.",
    "csp_delete_user_accounts_for_a_customer":
        "Deletes a customer user (soft delete): the user can sign in no more. It can be restored with csp_restore_a_user_for_a_customer "
        "for a limited time (about 30 days), after which it is gone for good.",
    "csp_withdraw_a_transfer":
        "Withdraws a pending subscription transfer. Cannot be undone; a new transfer has to be created.",
    "csp_remove_customer_user_from_a_role":
        "Deletes the user's assignment to the directory role; the user loses those rights. Can be undone by adding the role again (csp_set_user_roles_for_a_customer).",
    "csp_delete_application_consent":
        "Deletes the customer's consent for an application; the application loses access to the customer's tenant. Can be granted again with csp_create_application_consent.",
}
_CHANGES = {
    "csp_cancel_an_azure_marketplace_subscription": "Changes: cancels the subscription. Cannot be undone here.",
    "csp_cancel_an_azure_subscription": "Changes: cancels the Azure plan entitlement. It can be reactivated with csp_reactivate_an_azure_subscription only while Microsoft allows it.",
    "csp_reactivate_an_azure_subscription": "Changes: reactivates a cancelled Azure plan entitlement.",
    "csp_cancel_an_order_from_the_integration_sandbox": "Changes: cancels an order in the integration sandbox only. Cannot be undone.",
    "csp_cancel_a_new_commerce_migration_schedule": "Changes: cancels a scheduled new commerce migration. A new schedule can be created.",
    "csp_checkout_a_cart": "Changes: places the order in the cart; licenses are bought and billed. Cancellation depends on the offer and the cancellation window.",
    "csp_create_a_cart_with_add_ons": "Changes: creates a cart; nothing is bought until csp_checkout_a_cart.",
    "csp_update_a_cart": "Changes: overwrites the cart's line items with the body. Nothing is bought until checkout.",
    "csp_create_an_order_for_a_customer_of_an_indirect_reseller": "Changes: places an order; licenses are bought and billed. Cancellation depends on the offer and window.",
    "csp_accept_a_transfer": "Changes: accepts a subscription transfer; the subscriptions move to the new owner. Cannot be undone here.",
    "csp_reject_a_transfer": "Changes: rejects a pending subscription transfer. Cannot be undone; a new transfer has to be created.",
    "csp_create_a_transfer": "Changes: starts a subscription transfer to another partner or customer.",
    "csp_create_a_transfer_legacy": "Changes: starts a subscription transfer (legacy form).",
    "csp_remove_a_reseller_relationship_with_a_customer": "Changes: ends the reseller relationship with the customer; access to the customer's tenant is lost. Re-establishing it needs the customer's approval.",
    "csp_add_a_verified_domain_for_a_customer": "Changes: adds a verified domain to the customer's tenant. Can be removed in the tenant.",
    "csp_assign_licenses_to_a_user": "Changes: assigns or removes licences for one user (uses licence stock). Can be reversed with another call.",
    "csp_create_user_accounts_for_a_customer": "Changes: creates a user in the customer's tenant. It can be deleted with csp_delete_user_accounts_for_a_customer.",
    "csp_update_user_accounts_for_a_customer": "Changes: overwrites the given user fields (sparse update, old values are not kept); may reset the password.",
    "csp_restore_a_user_for_a_customer": "Changes: restores a deleted user.",
    "csp_set_user_roles_for_a_customer": "Changes: adds a user to a directory role (grants rights). Can be undone with csp_remove_customer_user_from_a_role.",
    "csp_convert_a_trial_subscription_to_paid": "Changes: converts a trial subscription to a paid one; billing starts. Cannot be undone here.",
    "csp_manage_billing_frequency_software_subs": "Changes: overwrites the subscription's billing frequency; the old value is not kept.",
    "csp_update_a_customer_s_usage_spending_budget": "Changes: overwrites the customer's Azure usage budget.",
    "csp_update_a_customer_s_billing_profile": "Changes: overwrites the customer's billing profile (needs the current etag).",
    "csp_update_partner_billing_profile": "Changes: overwrites the partner's billing profile (needs the current etag).",
    "csp_update_an_organization_profile": "Changes: overwrites the partner's organization profile.",
    "csp_update_legal_business_profile": "Changes: overwrites the partner's legal business profile.",
    "csp_update_support_profile": "Changes: overwrites the partner's support profile.",
    "csp_update_subscription_overage": "Changes: overwrites the subscription overage setting.",
    "csp_update_a_subscription_s_support_contact": "Changes: overwrites the subscription's support contact.",
    "csp_update_a_service_request": "Changes: updates a service request.",
    "csp_update_fraud_events_status": "Changes: sets the status of a fraud event.",
    "csp_update_customer_qualification_asynchronous": "Changes: sets the customer's qualification (for example Education); the update runs asynchronously.",
    "csp_create_migration": "Changes: starts a new commerce migration of a subscription. Cannot be undone here.",
    "csp_schedule_a_new_commerce_migration": "Changes: schedules a new commerce migration. It can be cancelled before it runs.",
    "csp_update_a_new_commerce_migration_schedule": "Changes: overwrites a migration schedule.",
    "csp_transition_a_new_commerce_subscription_post_ubscript_a9f2d2": "Changes: moves the subscription to another offer. Cannot be undone here.",
    "csp_transition_a_subscription_post_id_subscriptions_id_f_90a827": "Changes: upgrades the subscription to another offer. Cannot be undone here.",
    "csp_register_a_subscription": "Changes: registers the subscription for use.",
    "csp_activate_sandbox_subscription_azure_marketplace_products": "Changes: activates a sandbox subscription so billing starts (sandbox).",
    "csp_confirm_customer_consent_customer_agreement": "Changes: records the customer's acceptance of the agreement. Cannot be undone here.",
    "csp_create_a_customer_for_an_indirect_reseller": "Changes: creates a customer tenant. Cannot be deleted by this server outside the sandbox.",
    "csp_create_indirect_reseller_in_sandbox": "Changes: creates an indirect reseller (sandbox).",
    "csp_create_product_upgrade_entity": "Changes: starts a product upgrade. Cannot be undone here.",
    "csp_create_application_consent": "Changes: grants an application access to the customer's tenant. Can be removed with csp_delete_application_consent.",
    "csp_attaching_purchase_order_and_completing_po_details": "Changes: attaches purchase order details to an order.",
    "csp_create_a_new_configuration_policy_for_the_specified_customer": "Changes: creates a device configuration policy.",
    "csp_create_a_self_serve_policy": "Changes: creates a self-serve policy.",
    "csp_update_a_configuration_policy_for_the_specified_customer": "Changes: overwrites the policy with the body; the old values are not kept.",
    "csp_update_a_self_serve_policy": "Changes: overwrites the policy with the body; the old values are not kept.",
    "csp_upload_a_list_of_devices_for_the_specified_customer": "Changes: adds devices to an existing batch.",
    "csp_upload_a_list_of_devices_to_create_a_new_batch_for_t_bf922a": "Changes: creates a device batch with the devices; processing is asynchronous.",
    "csp_update_a_list_of_devices_with_a_policy": "Changes: assigns a policy to the devices; the earlier assignment is replaced.",
}

_PERSONAL = re.compile(r"user|customer|contact|profile|organization|reseller|partner|device|serviceRequest", re.I)


def _sensitive(op) -> str:
    n, p = op["name"], op["path"].lower()
    if n in SECRET_TOOLS:
        return ""
    if any(k in p for k in ("invoice", "billing", "usage", "utilization", "spending", "cost", "balance", "margin", "overage", "analytics", "ratecard")) or "invoice" in n or "margin" in n:
        return "Returns billing data: invoice and usage amounts, prices, costs, and the partner's margins. Not secrets."
    if "/users" in p or "directoryroles" in p or "licenses" in p:
        return "Returns the customer's user accounts: names, e-mail addresses and licence or role assignments. Passwords are withheld."
    if "profile" in p or "organization" in p or "legal" in p or "support" in p:
        return "Returns company profile data: legal and billing addresses, contacts, e-mail and phone. Not secrets."
    if "subscription" in p or "order" in p or "entitlement" in p or "migration" in p or "transition" in p or "transfer" in p:
        return "Returns the customer's subscriptions or orders: offers, quantities, prices, billing and commitment details. Not secrets."
    if "device" in p or "polic" in p:
        return "Returns device and policy data for the customer's tenant (serial numbers, policy settings). Not secrets."
    if "agreement" in p or "consent" in p:
        return "Returns agreement and consent records, including the names and e-mail of the signer."
    if "customers" in p or "partners" in p or "reseller" in p:
        return "Returns customer or partner account data: company names, domains, contacts, relationship status. Not secrets."
    return "Returns account data of the partner or its customers; secrets are withheld."


EFFECTS = {}
for _op in OPS:
    _n = _op["name"]
    if _op["cls"] in ("write", "high_risk"):
        EFFECTS[_n] = _DELETES.get(_n) or _CHANGES.get(_n) or {
            "POST": "Changes: creates or triggers something in Partner Center as the body says. Not undone by this server.",
            "PUT": "Changes: overwrites the record with the body; the old values are not kept.",
            "PATCH": "Changes: updates the record with the body.",
            "DELETE": "Deletes the record. Cannot be undone here.",
        }.get(_op["method"], "Changes data in Partner Center.")
    elif _op["cls"] == "restricted_read":
        EFFECTS[_n] = _sensitive(_op)
for _n in SECRET_TOOLS:
    EFFECTS[_n] = _CHANGES.get(_n, "")

OVERWRITES = tuple(n for n, o in ((o["name"], o) for o in OPS) if o["cls"] in ("write", "high_risk") and o["method"] in ("PUT", "PATCH"))
ADDITIVE = ("csp_create_a_cart_with_add_ons", "csp_create_a_new_configuration_policy_for_the_specified_customer", "csp_create_a_self_serve_policy",
            "csp_create_user_accounts_for_a_customer", "csp_add_a_verified_domain_for_a_customer", "csp_create_a_transfer", "csp_create_a_transfer_legacy",
            "csp_create_application_consent", "csp_set_user_roles_for_a_customer", "csp_upload_a_list_of_devices_for_the_specified_customer",
            "csp_upload_a_list_of_devices_to_create_a_new_batch_for_t_bf922a", "csp_create_migration", "csp_schedule_a_new_commerce_migration",
            "csp_create_indirect_reseller_in_sandbox", "csp_create_a_customer_for_an_indirect_reseller", "csp_create_product_upgrade_entity",
            "csp_restore_a_user_for_a_customer", "csp_update_a_list_of_devices_with_a_policy", "csp_update_fraud_events_status")
NOT_IDEMPOTENT = ("csp_checkout_a_cart", "csp_create_an_order_for_a_customer_of_an_indirect_reseller", "csp_assign_licenses_to_a_user")
