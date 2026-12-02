package com.example.lms.location;

import com.example.lms.location.domain.LastLocation;
import com.example.lms.location.domain.UserLocationConsent;
import com.example.lms.location.geo.GenericReverseGeocodingClient;
import com.example.lms.location.geo.ReverseGeocodingClient;
import com.example.lms.location.intent.LocationIntentDetector;
import com.example.lms.location.places.GenericPlacesClient;
import com.example.lms.location.places.PlacesClient;
import com.example.lms.location.repo.LastLocationRepository;
import com.example.lms.location.repo.UserLocationConsentRepository;
import com.example.lms.search.TraceStore;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.context.annotation.AnnotationConfigApplicationContext;

import java.time.Instant;
import java.util.Optional;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;

class LocationProviderFallbackTest {
    private static final String USER = "fixture-user";
    private final UserLocationConsentRepository consent = mock(UserLocationConsentRepository.class);
    private final LastLocationRepository locations = mock(LastLocationRepository.class);

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void onlyGenericLocationProvidersAreRegisteredAndCoordinatesStillRender() {
        try (var context = new AnnotationConfigApplicationContext()) {
            context.scan("com.example.lms.location.geo", "com.example.lms.location.places");
            context.refresh();
            assertThat(context.getBeansOfType(ReverseGeocodingClient.class).values())
                    .singleElement().isInstanceOf(GenericReverseGeocodingClient.class);
            assertThat(context.getBeansOfType(PlacesClient.class).values())
                    .singleElement().isInstanceOf(GenericPlacesClient.class);

            LastLocation position = new LastLocation();
            position.setLatitude(37.5);
            position.setLongitude(127.0);
            position.setAccuracy(14);
            position.setCapturedAt(Instant.now());
            when(consent.findByUserId(USER)).thenReturn(Optional.of(UserLocationConsent.of(USER, true)));
            when(locations.findByUserId(USER)).thenReturn(Optional.of(position));

            var service = service(context.getBean(ReverseGeocodingClient.class));
            assertThat(service.answerWhereAmI(USER)).hasValueSatisfying(answer -> assertThat(answer)
                    .contains("좌표 기준 추정 위치", "https://maps.google.com/?q=37.5,127.0"));
            assertThat(service.getResolvedAddress(USER)).isEmpty();
        }
    }

    @Test
    void deniedConsentPreventsReadingLocationOrCallingProvider() {
        var provider = mock(ReverseGeocodingClient.class);
        when(consent.findByUserId(USER)).thenReturn(Optional.of(UserLocationConsent.of(USER, false)));

        assertThat(service(provider).answerWhereAmI(USER)).isEmpty();
        verifyNoInteractions(locations, provider);
    }

    private LocationService service(ReverseGeocodingClient provider) {
        return new LocationService(consent, locations, mock(LocationIntentDetector.class), provider);
    }
}
