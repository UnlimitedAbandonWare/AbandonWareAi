# Match the Java snapshot contract without changing the file's owner or parent ACL.
[CmdletBinding()]
param([Parameter(Mandatory=$true)][string]$Path)
$ErrorActionPreference='Stop'

try {
    $item=Get-Item -LiteralPath $Path -Force
    if($item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)){
        throw 'seed-path-refused'
    }
    $owner=(Get-Acl -LiteralPath $Path).GetOwner([Security.Principal.SecurityIdentifier])
    # A new DACL removes explicit foreign ACEs as well as inherited permissions.
    # SID lookup avoids localized account names and whoami/file-owner mismatches.
    $private=[Security.AccessControl.FileSecurity]::new()
    $private.SetAccessRuleProtection($true,$false)
    $private.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new(
        $owner,[Security.AccessControl.FileSystemRights]::FullControl,
        [Security.AccessControl.AccessControlType]::Allow))
    Set-Acl -LiteralPath $Path -AclObject $private
    $observed=Get-Acl -LiteralPath $Path
    $rules=@($observed.GetAccessRules($true,$true,[Security.Principal.SecurityIdentifier]))
    if(-not $observed.AreAccessRulesProtected -or $rules.Count -ne 1 -or
       $observed.GetOwner([Security.Principal.SecurityIdentifier]) -ne $owner -or
       $rules[0].IdentityReference -ne $owner -or $rules[0].IsInherited -or
       $rules[0].AccessControlType -ne [Security.AccessControl.AccessControlType]::Allow -or
       $rules[0].FileSystemRights -ne [Security.AccessControl.FileSystemRights]::FullControl){
        throw 'seed-protection-unconfirmed'
    }
    exit 0
} catch {
    # Do not expose paths, account names, exception payloads, or seed contents.
    [Console]::Error.WriteLine('credential protection failed')
    exit 1
}
