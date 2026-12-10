"""Arayüzün kullandığı Flet 0.86 API'leri hâlâ var mı? (Flet sürümü değişince çalıştır.)"""
import sys

import flet as ft

tests = {}

# Border
try: ft.Border.all(1, '#aaa'); tests['Border.all'] = 'OK'
except Exception as e: tests['Border.all'] = str(e)

# Padding
try: ft.Padding.all(10); tests['Padding.all'] = 'OK'
except Exception as e: tests['Padding.all'] = str(e)
try: ft.Padding.symmetric(horizontal=10, vertical=5); tests['Padding.symmetric'] = 'OK'
except Exception as e: tests['Padding.symmetric'] = str(e)
try: ft.Padding.only(left=10, right=10); tests['Padding.only'] = 'OK'
except Exception as e: tests['Padding.only'] = str(e)

# Margin
try: ft.Margin.only(left=40); tests['Margin.only'] = 'OK'
except Exception as e: tests['Margin.only'] = str(e)
try: ft.Margin.symmetric(vertical=2); tests['Margin.symmetric'] = 'OK'
except Exception as e: tests['Margin.symmetric'] = str(e)

# BoxShadow
try:
    ft.BoxShadow(spread_radius=0, blur_radius=40, color='#c9a84c22', offset=ft.Offset(0, 8))
    tests['BoxShadow'] = 'OK'
except Exception as e: tests['BoxShadow'] = str(e)

# CrossAxisAlignment
try: ft.CrossAxisAlignment.CENTER; tests['CrossAxisAlignment'] = 'OK'
except Exception as e: tests['CrossAxisAlignment'] = str(e)

# Ref
try:
    r = ft.Ref()
    tests['Ref'] = 'OK'
except Exception as e: tests['Ref'] = str(e)

# RoundedRectangleBorder
try:
    ft.RoundedRectangleBorder(radius=8)
    tests['RoundedRectangleBorder'] = 'OK'
except Exception as e: tests['RoundedRectangleBorder'] = str(e)

for k, v in tests.items():
    status = 'OK' if v == 'OK' else 'XX'
    print(f'{status}: {k} = {v}')

failed = [k for k, v in tests.items() if v != 'OK']
if failed:
    print(f'>>> Uyumsuz Flet API: {", ".join(failed)}')
    sys.exit(1)
print('>>> Flet uyumluluk testi BASARILI!')
