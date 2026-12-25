Add-Type -AssemblyName System.Windows.Forms
$form = New-Object System.Windows.Forms.Form
$form.Text = $args[0]
$form.Width = 420
$form.Height = 200
$box = New-Object System.Windows.Forms.TextBox
$box.Name = 'SampleBox'
$box.Width = 360
$button = New-Object System.Windows.Forms.Button
$button.Name = 'SampleButton'
$button.Text = 'Apply'
$button.Top = 50
$button.Add_Click({ $button.Text = 'Applied' })
$form.Controls.Add($box)
$form.Controls.Add($button)
$form.Add_Shown({ $box.Select() })
[void]$form.ShowDialog()