package com.example.lms.assist;

/** Instructions for the existing single-image answer path; no separate model call. */
public enum NovaFocusLensMode {
    AUTO(""),
    SCENE("보이는 풍경·대상의 핵심 상황과 중요한 표시를 기본 1~2문장으로 요약하세요. 자세히 요청하면 필요한 내용을 더 설명하세요. 위치 단서·날씨·시간대는 사진에서 확인되는 것만 말하세요."),
    TEXT("보이는 글자를 그대로 옮기고 마지막에 요약 1줄을 쓰세요. 읽히지 않는 글자는 추측하지 마세요."),
    TRANSLATE("사진에 보이는 글자를 한국어로 번역하세요. 읽히지 않는 부분은 불확실하다고 표시하세요."),
    OBJECT("보이는 물건에 관한 질문의 핵심 답과 필요한 용도·주의점을 기본 1~2문장으로 설명하세요. 자세히 요청하면 더 설명하세요. 사진만으로 확인할 수 없는 이름이나 모델은 단정하지 마세요."),
    ASK("현재 사진을 근거로 사용자 질문에 짧게 핵심 답을 제시하는 것이 기본입니다(1~2문장). 자세히 요청하면 필요한 설명을 더하세요. 사진에서 확인할 수 없는 내용은 불확실하다고 말하세요.");

    private final String instruction;
    NovaFocusLensMode(String instruction){this.instruction=instruction;}
    @com.fasterxml.jackson.annotation.JsonCreator
    public static NovaFocusLensMode parse(String value){
        if(value==null)return AUTO;
        try{return valueOf(value);}catch(IllegalArgumentException invalid){throw new IllegalArgumentException("invalid_nova_settings");}
    }
    public NovaFocusLensMode resolve(String question){
        return this==AUTO?(question==null||question.isBlank()?SCENE:ASK):this;
    }
    public String question(String question,String imageBase64,boolean cameraAllowed){
        if(!cameraAllowed||imageBase64==null||imageBase64.isBlank())return question;
        return resolve(question).instruction+(question==null||question.isBlank()?"":"\n"+question);
    }
}
