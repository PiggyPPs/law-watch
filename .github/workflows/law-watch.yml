name: law-watch

on:
  schedule:
    # 毎週月曜 8:47（日本時間）＝ 日曜 23:47（UTC）
    - cron: "47 23 * * 0"
  workflow_dispatch:       # 手動で動かすとき
    inputs:
      days:
        description: "何日分さかのぼって取るか（ふだんは7。はじめては365）"
        default: "7"
      make_issue:
        description: "メール（Issue）を作る"
        type: boolean
        default: true

permissions:
  contents: write   # data/ と docs/ を保存するため
  issues: write     # メール（Issue）を作るため

concurrency:
  group: law-watch
  cancel-in-progress: false

jobs:
  run:
    runs-on: ubuntu-latest
    timeout-minutes: 30
    steps:
      - uses: actions/checkout@v4

      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"

      - name: 法令の更新を集める
        env:
          GITHUB_TOKEN: ${{ secrets.GITHUB_TOKEN }}
          NOTIFY_USER: ${{ github.repository_owner }}
          DAYS: ${{ inputs.days || '7' }}
          MAKE_ISSUE: ${{ (github.event_name == 'workflow_dispatch' && !inputs.make_issue) && '0' || '1' }}
        run: python law_watch.py

      - name: ページとデータを保存する
        run: |
          git config user.name "github-actions[bot]"
          git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
          git add data docs
          if git diff --cached --quiet; then
            echo "変更なし"
          else
            git commit -m "法令の動きを更新 $(TZ=Asia/Tokyo date +%Y-%m-%d)"
            git push
          fi
