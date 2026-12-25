# Report who has access to every mailbox in Microsoft 365

"Who can read the director's email?" takes more than one look to answer. Exchange Online has three separate permissions, and
the admin centre shows them one mailbox at a time:

| Permission | What it allows |
|---|---|
| **Full access** | Open the mailbox and read everything in it, but not send from it |
| **Send as** | Send mail that looks as if the mailbox's owner sent it |
| **Send on behalf** | Send mail marked "on behalf of" the owner |

## With PowerShell, for one tenant

Connect with the Exchange Online PowerShell module (`Install-Module ExchangeOnlineManagement`). Global Reader is enough, and
nothing here changes a mailbox.

```powershell
Connect-ExchangeOnline
$mailboxes = Get-EXOMailbox -ResultSize Unlimited -Properties GrantSendOnBehalfTo
```

### Full access

```powershell
$mailboxes | ForEach-Object {
    $box = $_.UserPrincipalName
    Get-EXOMailboxPermission -Identity $box |
        Where-Object { $_.AccessRights -like "Full*" -and $_.IsInherited -eq $false -and
            $_.Deny -eq $false -and $_.User -ne "NT AUTHORITY\SELF" } |
        Select-Object @{ Name = "Mailbox"; Expression = { $box } }, User
} | Export-Csv full-access.csv -NoTypeInformation
```

`NT AUTHORITY\SELF` is the owner's access to their own mailbox, so it's left out. This asks about one mailbox at a time, and
takes a while in a big tenant.

### Send as

```powershell
Get-EXORecipientPermission -ResultSize Unlimited |
    Where-Object { $_.Trustee -ne "NT AUTHORITY\SELF" } |
    Select-Object Identity, Trustee |
    Export-Csv send-as.csv -NoTypeInformation
```

### Send on behalf

```powershell
$mailboxes | Where-Object { $_.GrantSendOnBehalfTo } |
    Select-Object UserPrincipalName,
        @{ Name = "People"; Expression = { $_.GrantSendOnBehalfTo -join ", " } } |
    Export-Csv send-on-behalf.csv -NoTypeInformation
```

## What to look for

1. **People who have left.** A blocked account keeps its access, and gets it back if someone unblocks it.
2. **Guests and outside addresses.**
3. **Mailboxes that matter most:** directors, finance and HR. Ask the owner whether each name should be there.
4. **Groups.** If a permission belongs to a group, everyone in the group has it, so check who that is.

People can also share a single folder, such as their inbox or calendar, from Outlook. Those are separate again:
`Get-EXOMailboxFolderPermission` reads them one folder at a time.

These lists say who **can** open a mailbox. To see who **did**, [search the audit log](audit-log.md).

## Every client, every night

Office Sentry's **Mailbox permissions** report puts all three together for every client, by person and by mailbox, and flags
blocked accounts, guests and outside addresses.

![Mailbox permissions: who can open or send from each mailbox, with accounts to review flagged](../../../docs/screenshots/mailbox-permissions.png)

[Open Mailbox permissions in the demo](https://demo.officesentry.co.uk/across/mailbox-permissions) ·
[Example PDF](../../../examples/mailbox-permissions.pdf) · [Every Microsoft 365 report](reports.md) ·
[Install Office Sentry](../../../README.md#quick-start)

Checked on 24 December 2026 against Microsoft's pages on
[mailbox permissions](https://learn.microsoft.com/en-us/powershell/module/exchangepowershell/get-exomailboxpermission) and
[send as](https://learn.microsoft.com/en-us/powershell/module/exchangepowershell/get-exorecipientpermission).
