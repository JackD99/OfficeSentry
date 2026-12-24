# MFA status report for every Microsoft 365 client

A useful MFA report puts two lists side by side: **who has set up MFA**, and **who has to use it**. The accounts
that matter are where the two disagree, administrators first. For Fabrikam Dental Group, the fictional client in
our examples, it looks like this:

| Account | Set up MFA | Has to use it | What to do |
|---|---|---|---|
| **breakglass@fabrikam.example**, Global Administrator | No | No, every policy leaves it out | Fix it first. The password alone gets in |
| **aaron.smith@fabrikam.example** | No | Yes, by the policy for all users | Get it set up now. Until then, anyone with the password can set it up instead |
| **evelyn.shaw@fabrikam.example**, can become Global Administrator | Not known | Check the policies | Find out before you report it. [Why it isn't known](#when-registration-isnt-known) |

## What you need

- **For who has set it up:** Entra ID P1 or P2 in the client's tenant. Business Premium and E3 include P1.
- **For both lists:** an account with the Global Reader role. Reports Reader and Security Reader can open the first
  list too. For the per-user MFA page, Microsoft asks for Authentication Policy Administrator, which can also make
  changes.
- **For PowerShell:** the Microsoft Graph module. The first time, an administrator has to approve its
  `AuditLog.Read.All` permission.

Every step here only reads. The one thing it adds to the tenant is the approval for PowerShell.

## 1. List who has set it up

In the [Microsoft Entra admin centre](https://entra.microsoft.com), open **Entra ID → Authentication methods →
Activity**, then **Registration**. Or save the same list with PowerShell:

```powershell
Connect-MgGraph -Scopes "AuditLog.Read.All"
Get-MgReportAuthenticationMethodUserRegistrationDetail -All |
    Select-Object UserPrincipalName, IsAdmin, IsMfaRegistered, IsMfaCapable,
        @{ Name = "Methods"; Expression = { $_.MethodsRegistered -join ", " } } |
    Export-Csv mfa-registration.csv -NoTypeInformation
```

**You should get** one row for almost every enabled account. Some can be missing, as the next section explains. For
Fabrikam, breakglass@fabrikam.example has `False` under
`IsMfaRegistered` and no methods.

**If it's refused,** the tenant has no Entra ID P1 or P2, your account doesn't have one of the roles above, or nobody
has approved the permission for PowerShell yet.

### When registration isn't known

An account that's missing from the list isn't the same as an account without MFA. Microsoft's list can be 36 hours
behind, and it leaves out disabled and recently deleted accounts.

Two of Fabrikam's administrators are missing: evelyn.shaw@fabrikam.example and the guest
sam.carter@consultants.example. Report them as **not known**. Look again a day later, or open the account in Entra
and check its **Authentication methods**, before you say either way.

## 2. List who has to use it

A tenant can require MFA in more than one way, so check all three:

- **Conditional Access** (**Entra ID → Conditional Access → Policies**). Open each policy that asks for multifactor
  authentication or an authentication strength. Note who it includes and leaves out, which apps it covers, and
  whether it's **On** or only **Report-only**. If it leaves out a group, list the people in it.
- **Security Defaults** (**Entra ID → Overview → Properties → Manage security defaults**). Everyone has to register. Administrators are asked
  at every sign-in, and other people when Microsoft decides it's needed.
- **Per-user MFA** (**Users → All users → Per-user MFA**), the older setting.

**You should get** a list of people each policy covers and a list it leaves out. For Fabrikam, *CA002 — All users:
Require MFA* covers aaron.smith@fabrikam.example and leaves out breakglass@fabrikam.example.

## 3. Put the two together

Work down in this order:

1. Administrators who haven't set up MFA, or don't have to use it.
2. Anyone who hasn't set it up and doesn't have to use it.
3. People who have to use it but haven't set it up.
4. People who have set it up but don't have to use it. A password alone still gets in.
5. Accounts that aren't known. Check them before you count them.

Many tenants keep one emergency account out of their policies on purpose. It still needs a strong method, such as a
security key, and someone watching for sign-ins. Fabrikam's has neither a method nor a policy.

## Every client, every night

Office Sentry's **MFA coverage** report makes this comparison for every client each night, and keeps **not known**
apart from **not set up**.

![MFA coverage: who has set up MFA, who is required to, and where the two differ](../../../docs/screenshots/mfa.png)

- The **Clients** page puts every client's MFA figures side by side when you pick this report from its menu. Every
  figure opens the accounts behind it.
- Each figure shows its change over four weeks, so the monthly review can say "MFA up from 81% to 94%".
- **Conditional Access coverage** shows each policy in plain words and, for each person, which policy requires
  MFA and which ones exclude them, with groups expanded.
<!-- since 2.13.0 -->
- **Conditional Access in practice** shows what a report-only MFA policy would have done over the last 30 days:
  who would be asked for MFA, and which of them haven't set it up yet.
<!-- /since -->
- **Passwords and sign-in methods** goes further: who has a phishing-resistant method, and who relies on a
  text message or call.
  It counts the people with nothing else for each date Microsoft stops sending those codes (1 February 2027, and
  1 July 2027 for Global Administrators and external users), and **Coming up** lists them for every client.
- Checks fail on users without MFA, admins without MFA, admins no MFA policy covers and MFA that isn't
  enforced, and the failures land in the client's monthly review with what to do about them.

[Open MFA coverage in the demo](https://demo.officesentry.co.uk/across/mfa) ·
[Example PDF](../../../examples/mfa-coverage.pdf) · [Every check](../../../v2/docs/checks.md) ·
[Install Office Sentry](../../../README.md#quick-start)

Checked on 23 December 2026 against Microsoft's pages on
[the registration report](https://learn.microsoft.com/en-us/entra/identity/authentication/howto-authentication-methods-activity),
[its PowerShell and Graph version](https://learn.microsoft.com/en-us/graph/api/authenticationmethodsroot-list-userregistrationdetails),
[Conditional Access](https://learn.microsoft.com/en-us/entra/identity/conditional-access/policy-all-users-mfa-strength)
and [Security Defaults](https://learn.microsoft.com/en-us/entra/fundamentals/security-defaults).
