# 공지 모아보기

부산대 공지와 위비티·링커리어의 식품 관련 활동을 한 페이지에 모읍니다. 매일 아침 7시 17분(한국 시간) 무렵 자동으로 갱신됩니다.

- `keywords.py`: 분류 단어 목록. 분류를 바꾸고 싶으면 이 파일만 고치면 됩니다.
- `collect.py`: 세 사이트에서 글을 모으는 프로그램
- `docs/`: 화면(`index.html`)과 모은 글(`data.js`)
- `.github/workflows/update.yml`: 매일 자동으로 실행하는 설정

직접 실행하려면 `pip install -r requirements.txt` 후 `python collect.py`를 입력하고 `docs/index.html`을 엽니다.
