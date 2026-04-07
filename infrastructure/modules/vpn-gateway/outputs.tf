#===============================================================================
# VPN Gateway VM Module - Outputs
#===============================================================================

output "public_ip" {
  description = "Public IP address of the VPN gateway VM (give this to the remote admin)"
  value       = azurerm_public_ip.this.ip_address
}

output "private_ip" {
  description = "Private IP address of the VM within the Azure VNet"
  value       = azurerm_network_interface.this.private_ip_address
}

output "vm_id" {
  description = "Resource ID of the VM"
  value       = azurerm_linux_virtual_machine.this.id
}

output "principal_id" {
  description = "Principal ID of the VM's system-assigned managed identity"
  value       = azurerm_linux_virtual_machine.this.identity[0].principal_id
}

output "vm_name" {
  description = "Name of the VM"
  value       = azurerm_linux_virtual_machine.this.name
}

output "ssh_command" {
  description = "SSH command to connect to the VM"
  value       = "ssh ${var.admin_username}@${azurerm_public_ip.this.ip_address}"
}

output "configure_command" {
  description = "Command to run on the VM to configure the tunnel during the meeting"
  value       = "sudo vpn-configure <remote_ip> <remote_subnet> '<remote_wg_public_key>'"
}

output "get_public_key_command" {
  description = "Command to retrieve this VM's WireGuard public key"
  value       = "ssh ${var.admin_username}@${azurerm_public_ip.this.ip_address} sudo cat /etc/wireguard/publickey"
}
