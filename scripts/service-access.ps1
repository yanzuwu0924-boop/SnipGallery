# Use SecurityIdentifier directly. The service name may not yet be registered.
param(
    [Parameter(Mandatory)][string]$Folder,
    [Parameter(Mandatory)][string]$ServiceSid,
    [Parameter(Mandatory)][ValidateSet('grant','revoke','engine','state')][string]$Mode,
    [string]$OwnerSid
)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$acl = [IO.Directory]::GetAccessControl($Folder)
$sid = [Security.Principal.SecurityIdentifier]::new($ServiceSid)
function Add-GalleryRule($Principal, $Rights, $Inheritance, $Propagation) {
    $rule = [Security.AccessControl.FileSystemAccessRule]::new(
        $Principal, $Rights, $Inheritance, $Propagation, 'Allow')
    $acl.AddAccessRule($rule)
}
switch ($Mode) {
    'grant' {
        Add-GalleryRule $sid 'ReadAndExecute, CreateFiles' 'None' 'None'
        Add-GalleryRule $sid 'Modify' 'ObjectInherit' 'InheritOnly, NoPropagateInherit'
    }
    'revoke' { $acl.PurgeAccessRules($sid) }
    'engine' { Add-GalleryRule $sid 'ReadAndExecute' 'ContainerInherit, ObjectInherit' 'None' }
    'state' {
        $acl.SetAccessRuleProtection($true, $false)
        $inherit = 'ContainerInherit, ObjectInherit'
        foreach ($id in 'S-1-5-18', 'S-1-5-32-544') {
            Add-GalleryRule ([Security.Principal.SecurityIdentifier]::new($id)) 'FullControl' $inherit 'None'
        }
        Add-GalleryRule ([Security.Principal.SecurityIdentifier]::new($OwnerSid)) 'Read' $inherit 'None'
        Add-GalleryRule $sid 'Modify' $inherit 'None'
    }
}
[IO.Directory]::SetAccessControl($Folder, $acl)
