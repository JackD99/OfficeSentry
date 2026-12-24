# Staff sign-in with Microsoft

Let your team sign in with the Microsoft account they already use, under your own MFA and Conditional Access. It takes
about two minutes to set up, and passwords keep working until you turn them off.

> This only changes how your team gets into Office Sentry. Your clients don't have to approve anything, and Office
> Sentry's access to them stays the same.

## Setting it up

You need a Global Administrator of your **own** tenant.

1. Open **Settings → Microsoft sign-in** and press **Sign in to Microsoft**.
2. Enter the code on Microsoft's page and sign in. If Microsoft asks about *Microsoft Graph Command Line Tools*, accept:
   it's Microsoft's own tool, and it's what creates the app.
3. Go back to Office Sentry. In a few seconds it creates a small app called **Office Sentry sign-in**, makes you an admin
   on it and turns Microsoft sign-in on.
4. Press **Connect my Microsoft account**, so your existing account is linked.
5. Sign out, then press **Sign in with Microsoft** to try it.

Now [give your team access](#giving-people-access).

<details><summary>What the setup asks Microsoft for</summary>

Your sign-in is used once and not kept. It asks for three permissions:

- `Application.ReadWrite.All`, to create the app.
- `AppRoleAssignment.ReadWrite.All`, to make you an admin on it.
- `DelegatedPermissionGrant.ReadWrite.All`, to approve the sign-in for your tenant, so your team isn't asked.

The app itself reads no data. It only asks for `openid`, `profile` and `email`, which tell Office Sentry who signed in:
their name and sign-in address.

</details>

### If the wizard can't do everything

With a lesser role than Global Administrator, the page tells you which step is left. It's one of these, both under
*Enterprise applications → Office Sentry sign-in* in the Entra admin centre:

- **Nobody has a role yet**: *Users and groups → Add user/group*, then pick yourself and the Admin role.
- **Consent wasn't granted**: *Permissions → Grant admin consent*. Until then, people may see a Microsoft approval prompt
  the first time.

### Setting it up by hand

Use this if your Conditional Access blocks signing in with a code. Open *Set it up by hand instead* on the page, then:

1. Press **Make the certificate** and download its `.cer` file.
2. In the Entra admin centre, open *App registrations → New registration*. Name it `Office Sentry sign-in`, choose
   *Accounts in this organizational directory only*, and add the Web redirect address the page shows
   (`https://<your portal>/login/microsoft/callback`).
3. Under *Certificates & secrets → Certificates*, upload the `.cer` file.
4. Under *App roles*, create a role for *Users/Groups* with the value `Admin`. Add the others you'll use from
   [the table below](#giving-people-access), typed exactly as shown.
5. Under *Enterprise applications → Office Sentry sign-in → Properties*, set *Assignment required* to **Yes**. Under
   *Users and groups*, give yourself the Admin role.
6. Copy the app's *Application (client) ID* and *Directory (tenant) ID* into the form on the page and save. Then tick
   **Let staff sign in with Microsoft** and save.

## Giving people access

There are two parts: **their role comes from Entra, and their clients are chosen in Office Sentry.**

1. Press **Assign people in Entra** on the settings page. Add each person, or a group, and pick a role:

   | Role in Entra | Role in Office Sentry |
   |---|---|
   | `Admin` | **Administrator**: everything, including settings, clients and users |
   | `TeamLeader` | **Team leader** |
   | `Analyst` | **Second line** |
   | `FirstLine` | **First line** |
   | `AccountManager` | **Account manager** |
   | `Auditor` | **Auditor** |

2. Ask them to sign in. Their account appears under **Settings → Users** by itself.
3. Choose their clients on their user page.

*Settings → Roles* says what each role can do. Someone with several gets the first in the table.

**Change or remove someone in Entra, too.** A new role applies the next time they sign in. Someone you remove can't sign
in with Microsoft again, unless you [let in people with no role](#people-in-your-tenant-with-no-office-sentry-role).

**To choose clients before someone's first sign-in**, add them under **Settings → Users** with *Microsoft* under *How
they sign in* and their Microsoft sign-in name as the username.

**To use a role you made yourself**, create an app role in Entra (*App registrations → Office Sentry sign-in → App
roles*) with a value such as `ServiceDesk`. Then type that value beside your role under *Custom roles from Entra* on the
settings page.

### People who already have an account

They keep it, with their clients. It's linked in one of two ways:

- They press **Connect my Microsoft account** on their **My account** page.
- It happens by itself at their first Microsoft sign-in, if their Office Sentry username is their Microsoft sign-in name
  (the user principal name, such as `jo@yourmsp.com`). An email address that's different from it doesn't count.

**Disconnect** on their user page, or their own My account page, puts them back on a password. Only an Administrator can
disconnect another Administrator.

### Two-step sign-in

Office Sentry doesn't ask for its own code after a Microsoft sign-in, whatever `OFFICESENTRY_REQUIRE_MFA` says. **Require
MFA for the sign-in app in Entra** instead.

### People in your tenant with no Office Sentry role

They can't sign in, and we recommend you keep it that way. The **Your team's settings** card on the page has
the choice:

- **Can't sign in** (the default). They're told to ask an admin for a role.
- **Second line, with no clients until an admin grants some.** Anyone in your tenant who can reach the app gets in.
  Someone who already has an account and loses their role in Entra becomes Second line, and keeps their clients.

The second choice also needs *Assignment required* set to **No** under *Enterprise applications → Office Sentry sign-in →
Properties*. Otherwise Microsoft turns them away first (`AADSTS50105`).

## Confirming a change without a password

Changes an intruder would want, such as adding an Administrator, resetting someone's sign-in or changing where alerts go, ask
you to confirm it's you first. That way a stolen session can't make them.

Accounts with a password type it again, with their two-step code. If you sign in only with Microsoft, the **Confirm it's
you** page shows **Confirm with Microsoft** instead:

1. Press it and sign in to Microsoft again. Microsoft asks for your password and MFA, even if you're already signed in. Use the
   Microsoft account that's connected to yours; a different one confirms nothing.
2. Microsoft opens in a new tab. When it says you're confirmed, close that tab, go back to the one before it and press
   **Continue**. What you entered is still there, except passwords and keys, which you type again.

Connecting cloud storage and making a new recovery key ask before they show you the form, in the same tab.

You won't be asked again on that browser for ten minutes.

## Turning passwords off for staff

Once you've signed in with Microsoft yourself, set **Passwords for staff** to *Off* on the settings page. Your team can
then only sign in with Microsoft. Client accounts aren't affected.

If Microsoft sign-in ever breaks, this turns passwords back on from the server:

```bash
docker compose exec web python -m officesentry staff-sign-in --passwords on
```

Use `--off` instead of `--passwords on` to turn Microsoft sign-in off altogether. That brings passwords back too. Without
Docker, run `python -m officesentry staff-sign-in ...` in the Office Sentry folder.

## The certificate

The sign-in app has its own certificate, which lasts two years. Office Sentry reminds you 60 days before it expires. To
replace it without anyone noticing:

1. Press **Make a new certificate** on the settings page.
2. Upload the new `.cer` to the app registration, next to the old one.
3. Press **Switch to the new certificate**, then delete the old one in Entra.

Its private key is encrypted and can't be downloaded.

## Common errors

| What Microsoft says | What to do |
|---|---|
| *isn't assigned to Office Sentry yet* (AADSTS50105) | Assign the person a role under *Users and groups* on the enterprise app. |
| *The reply address doesn't match* (AADSTS50011) | Add the redirect URI shown on the settings page to the app registration (*Authentication → Web*). It must match `OFFICESENTRY_BASE_URL`. |
| *doesn't recognise Office Sentry's certificate* (AADSTS700027) | Upload the current `.cer` from the settings page to the app registration, or make a new certificate and upload that. |
| *hasn't been given consent* (AADSTS65001) | Grant admin consent under *Permissions* on the enterprise app. |
| *belongs to another tenant* (AADSTS50020) | The person signed in with an account outside your tenant (a client's, or a personal account). Guests aren't supported. |
| *only accepts accounts from the MSP's own tenant* (AADSTS50194) | Client sign-in is on but the sign-in app wasn't changed to accept other organisations ([client sign-in](client-sign-in.md#setting-it-up), step 1). Staff can use the *Sign in with Microsoft as staff* link meanwhile. |
| *Your Conditional Access policies blocked this sign-in* | Check the policy that applies to the sign-in app or the person. |

Every refused sign-in is in **Settings → Activity log** with the reason.
