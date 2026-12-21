'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { spawnSync } = require('node:child_process');
const root = path.resolve(__dirname, '..');
const temp = fs.mkdtempSync(path.join(os.tmpdir(), 'maui-state-'));
const python = `
import json, sys
from _maui_design_facts import xaml_layout
print(json.dumps(xaml_layout(sys.argv[1])[1], ensure_ascii=False))
`;
const header = '<ContentPage xmlns="http://schemas.microsoft.com/dotnet/2021/maui" xmlns:x="http://schemas.microsoft.com/winfx/2009/xaml" xmlns:local="clr-namespace:Demo">';
const cases = [
  ['default', '<Label x:Name="item" Text="A"/>', '活性', '表示'],
  ['literal', '<Label x:Name="item" Text="A" IsEnabled="False" IsVisible="False"/>', '非活性', '非表示'],
  ['parent', '<VerticalStackLayout IsEnabled="False" IsVisible="False"><Label x:Name="item" Text="A"/></VerticalStackLayout>', '非活性', '非表示'],
  ['binding', '<VerticalStackLayout IsEnabled="{Binding Enabled}" IsVisible="{Binding Visible}"><Label x:Name="item" Text="A"/></VerticalStackLayout>', '未確定', '未確定'],
  ['custom', '<local:CustomLayout><Label x:Name="item" Text="A"/></local:CustomLayout>', '未確定', '未確定'],
  ['external-style', '<Label x:Name="item" Text="A" Style="{StaticResource ExternalStyle}"/>', '未確定', '未確定'],
  ['target', '<VerticalStackLayout><VerticalStackLayout.Triggers><DataTrigger TargetType="VerticalStackLayout" Binding="{Binding X}" Value="True"><Setter TargetName="item" Property="IsVisible" Value="False"/></DataTrigger></VerticalStackLayout.Triggers><Label x:Name="item" Text="A"/></VerticalStackLayout>', '未確定', '未確定'],
  ['merged-external', '<ContentPage.Resources><ResourceDictionary><ResourceDictionary.MergedDictionaries><ResourceDictionary Source="External.xaml"/></ResourceDictionary.MergedDictionaries></ResourceDictionary></ContentPage.Resources><Label x:Name="item" Text="A"/>', '未確定', '未確定'],
  ['unrelated-keyed-style', '<ContentPage.Resources><ResourceDictionary><Style x:Key="Other" TargetType="Label"><Setter Property="IsVisible" Value="False"/></Style></ResourceDictionary></ContentPage.Resources><Label x:Name="item" Text="A"/>', '活性', '表示'],
];
try {
  for (const [name, body, active, visible] of cases) {
    const file = path.join(temp, name + '.xaml');
    fs.writeFileSync(file, header + body + '</ContentPage>');
    const run = spawnSync('python3', ['-c', python, file], { encoding: 'utf8',
      env: { ...process.env, PYTHONDONTWRITEBYTECODE: '1', PYTHONPATH: path.join(root, 'target/scripts') } });
    assert.equal(run.status, 0, run.stderr);
    const item = JSON.parse(run.stdout).find(item => item.name === 'item');
    assert.ok(item, name);
    assert.deepEqual([item.active, item.visible], [active, visible], name);
  }
  const caption = '<Label Grid.Column="0" Text="項目名" Style="{StaticResource FieldLabelStyle}"/>';
  const value = '<Label x:Name="item" Grid.Column="1" Text="{Binding Value}" Style="{StaticResource ValueLabelStyle}"/>';
  const labelCases = [
    ['pair', caption + value, '項目名'],
    ['multiple', caption + value + '<Label Grid.Column="2" Text="別の値"/>', ''],
    ['heading', caption.replace('FieldLabelStyle', 'HeadingStyle') + value, ''],
    ['binding-caption', caption.replace('項目名', '{Binding Caption}') + value, ''],
    ['row', caption + value.replace('Grid.Column="1"', 'Grid.Column="1" Grid.Row="1"'), ''],
    ['column', caption + value.replace('Grid.Column="1"', 'Grid.Column="2"'), ''],
    ['span', caption.replace('Grid.Column="0"', 'Grid.Column="0" Grid.ColumnSpan="2"') + value, ''],
  ];
  for (const [name, body, expected] of labelCases) {
    const file = path.join(temp, 'label-' + name + '.xaml');
    fs.writeFileSync(file, header + '<Grid>' + body + '</Grid></ContentPage>');
    const run = spawnSync('python3', ['-c', python, file], { encoding: 'utf8',
      env: { ...process.env, PYTHONDONTWRITEBYTECODE: '1', PYTHONPATH: path.join(root, 'target/scripts') } });
    assert.equal(run.status, 0, run.stderr);
    const item = JSON.parse(run.stdout).find(item => item.name === 'item');
    assert.equal(item.label, expected, name);
    if (name === 'pair') assert.equal(item.src.length, 2, 'caption source is preserved');
  }
  console.log('MAUI state cases: ' + cases.length + '; label cases: ' + labelCases.length + ' passed');
} finally {
  fs.rmSync(temp, { recursive: true, force: true });
}
