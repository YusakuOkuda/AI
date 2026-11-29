# Warehouse Numbers FPS

LAN対戦型の数字入力FPSです。現在は開発段階1で、Panda3Dの起動基盤、タイトル画面、ローカル設定の読み込みと保存を用意しています。

## 起動

Python 3.10以降をインストール後、ゲームディレクトリで実行します。

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python main.py
```

設定はWindowsのユーザーデータ領域に保存されます。設定ファイルが読めない場合は初期値で起動します。

## 操作（タイトル画面）

- Enter: 開発中のゲーム画面へ進む
- Esc: 終了
- F11: ウィンドウ表示とフルスクリーン表示を切り替え

この段階ではLAN対戦機能はまだ実装していません。
