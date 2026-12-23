import type * as vs from 'vscode';
import {id} from './core';

export function html(webview:vs.Webview,root:vs.Uri){
    const nonce=id();
    const asset=(path:string)=>webview.asWebviewUri(root.with({path:root.path+'/'+path})).toString();
    return `<!doctype html><html lang="ko">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src ${webview.cspSource}; script-src 'nonce-${nonce}'; base-uri 'none'; form-action 'none';">
<meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="stylesheet" href="${asset('media/chat.css')}">
<title>QAgent</title></head>
<body>
<header>
 <div class="head"><strong id="project">QAgent</strong>
 <button data-cmd="newChat" title="새 대화" aria-label="새 대화">＋</button>
 <button data-cmd="history" title="대화 이력" aria-label="대화 이력">◷</button>
 <button data-cmd="settings" title="설정" aria-label="설정">⚙</button></div>
 <div class="head meta"><button id="model" data-cmd="model">연결 확인</button>
 <button id="manage" class="link" aria-controls="manager" aria-expanded="false">모델 관리</button>
 <button id="switch" data-cmd="switch">서버 시작</button></div>
 <div id="source" hidden></div>
 <div id="policy" role="status"></div>
</header>
<main id="scroll" aria-label="대화">
 <section id="manager" hidden aria-label="모델 관리">
   <div class="head"><strong>모델 관리</strong><button id="closeManager">대화로 돌아가기</button></div>
   <div class="panel">
    <b>로컬 모델 · Qwen4 35B A3B</b>
    <small>UD-Q4_K_XL · 2조각 · 33.75 GiB · 실행 환경 진단 후 설치</small>
    <button data-cmd="localSetup">로컬 모델 설정 시작</button>
    <div class="pair"><button data-cmd="hardware">장치 및 추천</button><button data-cmd="catalog">설치 · 재개 · 복구</button></div>
    <div class="pair"><button data-cmd="verifyModel">파일 검증</button><button data-cmd="switch">서버 관리</button></div>
    <div class="pair"><button data-cmd="runtime">실행 환경 설치</button><button data-cmd="connectionTest">연결 검사</button></div>
    <small>실제 전송은 설치 확인 후에만 시작합니다. Esc로 일시 중지합니다.</small>
   </div>
   <div class="panel"><b>이 프로젝트</b>
    <div id="currentModel" class="body">내장 분석</div>
    <div class="pair"><button data-cmd="owned">모델 파일 선택</button><button data-cmd="provider">변경 · 삭제</button></div>
    <div id="executionState" role="status">실행 권한 확인 중</div>
    <button data-cmd="settings">사용자 설정에서 실행 권한 확인</button>
    <small>기본 차단 · 명령 팔레트에서 ‘QAgent: 모델 실행 허용’ 또는 ‘모델 실행 차단’을 선택하세요. CPU 전용 창에서는 허용할 수 없습니다.</small>
    <small>사용자 프로필을 삭제해도 원본 파일은 남습니다. 연결과 전송은 별도 승인이 필요합니다.</small>
   </div>
   <details><summary>설치 연습 · 합성 파일</summary>
   <div class="head"><strong>설치 연습</strong><span class="simulation">시뮬레이션</span></div>
   <p>연습 영역에는 배포된 모델 없음 · 합성 파일만 생성합니다. 모델을 내려받거나 실행하지 않습니다.</p>
   <div class="tiers"><div><b>고사양</b><small>로컬 설치 연습</small></div>
   <button disabled title="성능 및 호환성 검증 전">저사양<br>검증 대기</button></div>
   <label for="sample">연습 파일</label>
   <select id="sample"><option value="draft">코드 작성 · 4 MiB</option><option value="review">코드 리뷰 · 6 MiB</option></select>
   <div id="storage" class="muted"></div>
   <div class="pair"><button data-transfer="folder">폴더 선택</button><button data-transfer="default">기본 위치</button></div>
   <div class="panel">
    <div class="head"><strong id="assetState" role="status">설치 상태 확인</strong><button data-transfer="status">새로 고침</button></div>
    <progress id="meter" aria-label="합성 파일 전송률" max="1" value="0"></progress>
    <div id="volume"></div><div id="space" class="muted"></div>
    <details><summary>무결성 정보</summary><code id="fingerprint"></code><div id="isolated"></div></details>
    <div id="assetError" role="alert" class="error"></div>
    <div class="assetActions">
      <button data-transfer="install" class="primary" disabled>설치 연습</button>
      <button data-transfer="pause" hidden>일시 중지</button><button data-transfer="resume" hidden>재개</button>
      <button data-transfer="retry" hidden>재시도</button><button data-transfer="cancel" hidden>전송 취소</button>
      <button data-transfer="verify" hidden>무결성 검사</button><button data-transfer="remove" hidden>파일 제거</button>
    </div>
   </div>
   </details>
   <div class="pair"><button data-cmd="doctor">환경 진단</button><button data-cmd="resetSetup">연결 설정 초기화</button></div>
 </section>
 <section id="intro">
  <svg width="36" height="36" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M11 3h2a8 8 0 0 1 8 8v1a8 8 0 0 1-3 6l2 4-7-2h-2a8 8 0 0 1-8-8v-1a8 8 0 0 1 8-8Z"/><path d="m10 9-3 2.5 3 2.5m4-5 3 2.5-3 2.5"/></svg>
  <h2 id="welcome">프로젝트 연결</h2>
  <p id="welcomeBody">WSL 창에서 신뢰하는 QAgent 엔진을 연결하세요.</p>
  <section id="firstSteps" class="panel" hidden>
   <div class="head"><strong>처음 시작하기</strong><button data-cmd="introDone">접기</button></div>
   <h3>모델 없이 바로 시작 · 기본</h3>
   <p>검색, 호출 관계, 구현 이유와 변경 영향을 내 컴퓨터에서 확인합니다.</p>
   <button data-cmd="sampleOpen" class="primary">예제 프로젝트 열기</button>
   <button data-cmd="openFolder" id="pickProject">내 Python 폴더 열기</button>
   <button data-cmd="offline" id="basic">이 폴더에서 모델 없이 시작</button>
   <details><summary>내 컴퓨터에서 AI 실행</summary>
    <p>생성, 리뷰와 수정 제안에는 모델이 필요합니다. 실행을 허용한 뒤 장치와 설치 공간을 확인하세요. 설치 전 다시 묻습니다.</p>
    <button data-cmd="localSetup">사양 확인 및 추천 설정</button>
    <button id="startManager">모델 관리와 설치 안내</button>
   </details>
   <details><summary>기존 모델 연결</summary>
    <button data-cmd="owned">내 GGUF 파일 선택</button>
    <button data-cmd="endpoint">llama.cpp 또는 호환 서버 연결</button>
   </details>
  </section>
  <div class="primaryset">
  <button data-cmd="why"><b>ƒ</b> 왜 이렇게 구현했나요?</button>
  <div class="pair">
   <button data-cmd="whyGit">Git 변경 이유</button>
   <button data-cmd="index">색인 갱신</button>
  </div></div>
  <button data-cmd="explain"><b>ƒ</b> 커서가 있는 함수 설명</button>
  <button data-cmd="gitReview"><b>±</b> Git 변경 사항 리뷰</button>
  <button id="seed"><b>↻</b> 리팩토링 제안 작성</button>
  <h3>내 환경</h3>
  <details id="health"><summary>설치 상태 확인</summary><div id="checks" class="body"></div></details>
  <button id="tourAgain" data-cmd="sampleOpen" hidden>예제 다시 보기</button>
  <details id="connection"><summary>고급 설정 · 모델과 외부 서비스</summary>
   <p>로컬 파일과 서버를 선택할 수 있습니다. 연결 전에 대상과 전송 범위를 확인하세요.</p>
  <button data-cmd="owned"><b>＋</b> 내 컴퓨터의 모델</button>
  <button data-cmd="endpoint"><b>↔</b> 로컬 서버 연결</button>
  <button data-cmd="api"><b>↗</b> 외부 API 연결 · 비용 발생 가능</button>
  <button data-cmd="engine"><b>＋</b> 엔진 폴더 선택</button>
  </details>
  <div class="pair">
  <button data-cmd="doctor"><b>✓</b> 환경 진단</button>
  <button data-cmd="help"><b>?</b> 사용 방법</button>
  </div>
 </section>
 <div id="thread" role="log"></div>
 <article id="stream" hidden><strong>QAgent</strong><div id="draft" class="body"></div></article>
</main>
<button id="jump" hidden>↓ 최신 메시지</button>
<footer>
 <section id="download" aria-label="설치 진행" hidden>
  <progress id="downloadMeter" aria-label="받은 비율"></progress><div id="downloadInfo"></div>
  <button data-cmd="cancel" id="pauseDownload">일시 중지</button>
 </section>
 <div id="progress" role="status"></div>
 <div id="chips" aria-label="현재 문서 및 첨부 문맥"></div>
 <div class="composer">
  <div id="needModel" hidden>이 작업에는 모델 연결이 필요합니다. <button id="guideModel" class="link">설정 방법 보기</button></div>
  <textarea id="text" aria-label="한국어 요청" placeholder="코드에 대해 질문하세요" rows="3" maxlength="10000"></textarea>
  <div class="head">
  <button data-cmd="context" title="문맥에 파일 추가">＋ 문맥</button>
  <select aria-label="작업 유형" id="mode">
  <option value="why" selected>구현 이유</option><option value="ask">AI 질문</option><option value="search">검색</option><option value="callers">호출 관계</option><option value="review">리뷰</option>
  <option value="plan">수정 계획</option><option value="edit">수정 제안</option><option value="generate">코드 생성</option>
  <option value="refactor">리팩토링</option><option value="testgen">테스트 생성</option></select>
  <button id="send" class="primary" title="전송 · Ctrl+Enter">보내기 ↑</button>
  <button id="stop" class="action" data-cmd="cancel" aria-label="진행 중인 작업 중단" title="중단 · Esc" hidden>■ 중단</button>
  </div>
 </div>
 <div class="hint"><span id="support">로컬 전용</span><button data-cmd="undo">되돌리기</button><button data-cmd="recover">복구</button></div>
</footer>
<script nonce="${nonce}" src="${asset('dist/chat.js')}"></script>
</body></html>`;
}
