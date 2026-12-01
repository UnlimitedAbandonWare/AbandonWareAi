package com.example.lms.service.correction;

import java.util.Collections;
import java.util.Set;



public interface DomainTermDictionary {
    Set<String> findKnownTerms(String text);

    /** 음소 후보 생성(tile T2)용 전체 보호어 목록; 기본 구현은 비어 있어 기존 구현체 동작을 바꾸지 않는다. */
    default Set<String> allTerms(){return Collections.emptySet();}
}
