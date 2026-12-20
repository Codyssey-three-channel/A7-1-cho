# 프론트엔드 (React + Vite)

```bash
npm install
npm run dev      # http://localhost:5173 (백엔드 CORS 허용 포트라 고정)
npm run build    # dist/ 생성
```

- 백엔드 주소: 환경변수 `VITE_API_BASE` (기본 `http://localhost:8000`)
- 화면: 대시보드(섹터·카메라 상태, 이미지/동영상 점검 실행) / 알람 처리 / 보고서(일·주·월, 아래에 "질문으로 조회": 생성 SQL과 결과 표) / 구역 설정(점 4개 폴리곤)
- 상태 색: 초록 정상, 노랑 경계, 빨강 위반, 회색 줄무늬 점검 불가(위반 없음 아님), 연회색 점검 이력 없음, 빨간 점선 고위험 잠정 알람
