# Report on external sharing in SharePoint and OneDrive

To know what a company shares outside, you need three answers: what the settings **allow**, which guests **exist**, and which
files are **actually shared**. The first two take minutes. The third is the hard one, because Microsoft's free report covers one
site at a time and leaves out the riskiest links.

## 1. What the settings allow

In the SharePoint admin centre, **Policies → Sharing** has the limit for the whole tenant. A site can be stricter than that
limit, but not looser.

To list what every site allows, open Windows PowerShell 5.1, the one built into Windows, and install Microsoft's SharePoint
module: `Install-Module Microsoft.Online.SharePoint.PowerShell -Scope CurrentUser`. Sign in as a SharePoint Administrator, and put
the tenant's name in place of `contoso`. These commands only read, although that role can change settings:

```powershell
Connect-SPOService -Url https://contoso-admin.sharepoint.com
Get-SPOSite -Limit All |
    ForEach-Object { Get-SPOSite -Identity $_.Url } |
    Select-Object Url, SharingCapability |
    Export-Csv site-sharing.csv -NoTypeInformation
```

It asks for each site a second time on purpose. When you list them all at once, Microsoft leaves the sharing setting out and may
show a default instead. OneDrive isn't in the list.

Microsoft says you also need to be an administrator of each site. If a site gives an error, it's missing from the file, so check
that one in the admin centre: **Sites → Active sites**, then the site's **Settings** tab.

| `SharingCapability` | Who files can be shared with |
|---|---|
| **Disabled** | Nobody outside |
| **ExistingExternalUserSharingOnly** | Guests who are already in the tenant |
| **ExternalUserSharingOnly** | New and existing guests, who have to sign in or enter a code |
| **ExternalUserAndGuestSharing** | Anyone who has the link, without signing in |

Look at the last kind first.

## 2. Which guests exist

This uses the Microsoft Graph PowerShell module (`Install-Module Microsoft.Graph -Scope CurrentUser`) and only reads. The first
time, an administrator has to approve `User.Read.All`, which is read-only too.

```powershell
Connect-MgGraph -Scopes "User.Read.All"
Get-MgUser -All -Filter "userType eq 'Guest'" `
    -Property DisplayName, Mail, CreatedDateTime, ExternalUserState |
    Select-Object DisplayName, Mail, CreatedDateTime, ExternalUserState |
    Export-Csv guests.csv -NoTypeInformation
```

`PendingAcceptance` means the invitation was never used. A guest on this list may have access to a lot or to nothing: the list
doesn't say.

## 3. What is actually shared

**One site at a time, free.** As an administrator of the site, open **Settings → Site usage**, find **Shared with external
users** and choose **Run report**. Pick a folder only the owners can open, because the file it saves lists everyone's
access. In OneDrive, it's under **Settings → OneDrive settings → More settings → Run sharing report**.

**It leaves out "Anyone" links,** and links that were emailed but never opened. A clean report doesn't mean that nothing is
open to the public.

**The whole tenant, at a cost.** **Reports → Data access governance** in the SharePoint admin centre shows which sites have the
most sharing links and how many of them are "Anyone" links. The full set needs SharePoint Advanced Management, and Microsoft 365
E5 includes part of it. It counts links for each site rather than naming the files.

## What to do about it

1. Remove "Anyone" links nobody needs. Make the rest view-only, with an end date.
2. Set the tenant's limit to **New and existing guests**, so everyone outside has to sign in.
3. Remove guests who haven't signed in for months. [Find inactive users](inactive-users.md) covers guests too.
4. Ask the owner of each site shared outside whether it still needs to be.

## Every client, every night

Office Sentry lists the files themselves, "Anyone" links included, across every SharePoint site and OneDrive it can read:

- **Shared files:** every file and folder shared with anyone, with people outside, or with the whole organisation.
- **File and folder permissions:** who can open each one, who shared it, when the link ends, and what was shared in the last 30 days.
- **Outside organisations:** which other companies can still reach something, through files, guest accounts, teams or
  mailboxes.

![File and folder permissions: who can open each shared file, and how they got access](../../../docs/screenshots/file-permissions.png)

[Open Shared files in the demo](https://demo.officesentry.co.uk/across/shared-files) ·
[Every Microsoft 365 report](reports.md) · [What Office Sentry reads](../../../v2/docs/what-office-sentry-reads.md) ·
[Install Office Sentry](../../../README.md#quick-start)

Checked on 24 December 2026 against Microsoft's pages on
[the site sharing report](https://learn.microsoft.com/en-us/sharepoint/sharing-reports),
[data access governance](https://learn.microsoft.com/en-us/sharepoint/data-access-governance-reports) and
[each site's setting](https://learn.microsoft.com/en-us/powershell/module/microsoft.online.sharepoint.powershell/get-sposite).
